use agent_core::{error::AgentError, RepoId, RepoInfo, Result};
use git2::{Repository, StatusOptions};
use serde::{Deserialize, Serialize};
use std::path::{Path, PathBuf};

fn is_worktree_read_error(err: &git2::Error) -> bool {
    matches!(
        err.class(),
        git2::ErrorClass::Os | git2::ErrorClass::Filesystem | git2::ErrorClass::Worktree
    ) && matches!(
        err.code(),
        git2::ErrorCode::Locked | git2::ErrorCode::GenericError | git2::ErrorCode::NotFound
    )
}

fn is_tracked_change(status: git2::Status) -> bool {
    status.is_wt_modified()
        || status.is_wt_deleted()
        || status.is_wt_renamed()
        || status.is_wt_typechange()
        || status.is_index_modified()
        || status.is_index_new()
        || status.is_index_deleted()
        || status.is_index_renamed()
        || status.is_index_typechange()
        || status.is_conflicted()
}

pub struct GitRepo {
    repo: Repository,
    root: PathBuf,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct GitCommitInfo {
    pub id: String,
    pub short_id: String,
    pub summary: String,
    pub author: String,
    pub timestamp: i64,
}

impl GitRepo {
    pub fn open<P: AsRef<Path>>(path: P) -> Result<Self> {
        let repo = Repository::discover(path.as_ref())
            .map_err(|e| AgentError::Git(format!("Failed to open repository: {}", e)))?;
        let root = repo
            .workdir()
            .ok_or_else(|| AgentError::Git("Bare repository not supported".into()))?
            .canonicalize()
            .map_err(|e| AgentError::Git(format!("Failed to resolve worktree root: {e}")))?;
        Ok(Self { repo, root })
    }

    pub fn root_path(&self) -> &Path {
        &self.root
    }

    pub fn head_commit_id(&self) -> Result<Option<String>> {
        match self.repo.head() {
            Ok(head) => match head.target() {
                Some(oid) => Ok(Some(oid.to_string())),
                None => Ok(None),
            },
            Err(e)
                if e.code() == git2::ErrorCode::UnbornBranch
                    || e.code() == git2::ErrorCode::NotFound =>
            {
                Ok(None)
            }
            Err(e) => Err(AgentError::Git(format!("Failed to read HEAD: {}", e))),
        }
    }

    pub fn current_branch(&self) -> Result<Option<String>> {
        match self.repo.head() {
            Ok(head) => {
                if head.is_branch() {
                    Ok(head.shorthand().map(|s| s.to_string()))
                } else {
                    Ok(Some("HEAD (detached)".to_string()))
                }
            }
            Err(e)
                if e.code() == git2::ErrorCode::UnbornBranch
                    || e.code() == git2::ErrorCode::NotFound =>
            {
                Ok(None)
            }
            Err(e) => Err(AgentError::Git(format!(
                "Failed to read current branch: {}",
                e
            ))),
        }
    }

    pub fn status_summary(&self) -> Result<(bool, usize, usize)> {
        let mut opts = StatusOptions::new();
        opts.include_untracked(true);
        opts.renames_head_to_index(true);
        opts.renames_index_to_workdir(true);

        let statuses = match self.repo.statuses(Some(&mut opts)) {
            Ok(statuses) => statuses,
            Err(e) if is_worktree_read_error(&e) => {
                let staged = self.staged_diff_paths().unwrap_or_default().len();
                return Ok((false, staged, 0));
            }
            Err(e) => return Err(AgentError::Git(format!("Failed to query status: {}", e))),
        };

        let mut modified = 0;
        let mut untracked = 0;

        for entry in statuses.iter() {
            let status = entry.status();
            if status.is_wt_new() {
                untracked += 1;
            } else if is_tracked_change(status) {
                modified += 1;
            }
        }

        let is_clean = modified == 0 && untracked == 0;
        Ok((is_clean, modified, untracked))
    }

    /// Generates a status fingerprint of all uncommitted files and modification times.
    /// Used by daemon watcher to prevent repeated re-indexing of unchanged dirty repositories.
    pub fn status_fingerprint(&self) -> Result<String> {
        let mut opts = StatusOptions::new();
        opts.include_untracked(true);
        opts.recurse_untracked_dirs(true);
        opts.renames_head_to_index(true);

        let statuses = match self.repo.statuses(Some(&mut opts)) {
            Ok(statuses) => statuses,
            Err(e) if is_worktree_read_error(&e) => {
                return Ok(String::from("unreadable-worktree"));
            }
            Err(e) => return Err(AgentError::Git(format!("Failed to query status: {}", e))),
        };

        let mut entries = Vec::new();
        for entry in statuses.iter() {
            if let Some(path) = entry.path() {
                let status_bits = entry.status().bits();
                let full_path = self.root.join(path);
                let meta = std::fs::symlink_metadata(&full_path).ok();
                let mtime = meta
                    .as_ref()
                    .and_then(|metadata| metadata.modified().ok())
                    .map(|modified| format!("{modified:?}"))
                    .unwrap_or_default();
                let len = meta.as_ref().map(|metadata| metadata.len()).unwrap_or(0);
                entries.push(format!("{path}:{status_bits}:{mtime}:{len}"));
            }
        }
        entries.sort();
        Ok(entries.join(";"))
    }

    /// Untracked and ignored worktree paths, with ignored directories expanded to files.
    pub fn list_untracked_and_ignored(&self) -> Result<Vec<String>> {
        let mut opts = StatusOptions::new();
        opts.include_untracked(true)
            .include_ignored(true)
            .recurse_untracked_dirs(true)
            .recurse_ignored_dirs(true);
        let statuses = match self.repo.statuses(Some(&mut opts)) {
            Ok(statuses) => statuses,
            Err(e) if is_worktree_read_error(&e) => {
                return Ok(Vec::new());
            }
            Err(e) => return Err(AgentError::Git(format!("Failed to query status: {}", e))),
        };
        let mut paths = Vec::new();
        for entry in statuses.iter() {
            let status = entry.status();
            if !(status.is_wt_new() || status.is_ignored()) {
                continue;
            }
            if let Some(path) = entry.path() {
                paths.push(path.to_string());
            }
        }
        paths.sort();
        paths.dedup();
        Ok(paths)
    }

    pub fn info(&self) -> Result<RepoInfo> {
        let id = RepoId::from_path(&self.root);
        let name = self
            .root
            .file_name()
            .and_then(|n| n.to_str())
            .unwrap_or("unnamed_repo")
            .to_string();

        let head_commit = self.head_commit_id()?;
        let branch = self.current_branch()?;
        let (is_clean, modified_count, untracked_count) = self.status_summary()?;

        Ok(RepoInfo {
            id,
            name,
            root_path: self.root.clone(),
            head_commit,
            branch,
            is_clean,
            modified_count,
            untracked_count,
        })
    }

    /// List relative paths of all files tracked by Git HEAD / index.
    pub fn list_tracked_files(&self) -> Result<Vec<String>> {
        let index = self
            .repo
            .index()
            .map_err(|e| AgentError::Git(format!("Failed to get index: {}", e)))?;

        let mut files = Vec::new();
        for entry in index.iter() {
            if let Ok(path) = std::str::from_utf8(&entry.path) {
                files.push(path.to_string());
            }
        }
        Ok(files)
    }

    /// Look up the Git blob OID for a relative file path.
    pub fn get_blob_id(&self, relative_path: &str) -> Result<Option<String>> {
        let index = self
            .repo
            .index()
            .map_err(|e| AgentError::Git(format!("Failed to get index: {}", e)))?;

        if let Some(entry) = index.get_path(Path::new(relative_path), 0) {
            Ok(Some(entry.id.to_string()))
        } else {
            Ok(None)
        }
    }

    /// Map relative tracked stage-0 paths to their Git blob OID strings in one index open.
    pub fn list_blob_ids(&self) -> Result<std::collections::HashMap<String, String>> {
        let index = self
            .repo
            .index()
            .map_err(|e| AgentError::Git(format!("Failed to get index: {}", e)))?;
        let mut blobs = std::collections::HashMap::with_capacity(index.len());
        for entry in index.iter() {
            if ((entry.flags >> 12) & 0x3) != 0 {
                continue;
            }
            if let Ok(path) = std::str::from_utf8(&entry.path) {
                blobs.insert(path.to_string(), entry.id.to_string());
            }
        }
        Ok(blobs)
    }

    /// Read a regular UTF-8 evidence blob at an exact commit, with a size cap.
    pub fn read_text_at_commit(
        &self,
        commit_id: &str,
        relative_path: &str,
        max_bytes: u64,
    ) -> Result<String> {
        use agent_core::{contain::reject_escaping_relative, SecretPattern};
        let path = Path::new(relative_path);
        reject_escaping_relative(path)?;
        if SecretPattern::is_secret(path) {
            return Err(AgentError::Security(
                "secret filename is not evidence".into(),
            ));
        }
        let oid = git2::Oid::from_str(commit_id)
            .map_err(|e| AgentError::Git(format!("Invalid evidence commit: {e}")))?;
        let commit = self
            .repo
            .find_commit(oid)
            .map_err(|e| AgentError::Git(format!("Evidence commit unavailable: {e}")))?;
        let tree = commit
            .tree()
            .map_err(|e| AgentError::Git(format!("Evidence tree unavailable: {e}")))?;
        let entry = tree
            .get_path(path)
            .map_err(|e| AgentError::Git(format!("Evidence path unavailable at commit: {e}")))?;
        if !matches!(entry.filemode(), 0o100644 | 0o100755) {
            return Err(AgentError::Security(
                "evidence blob is not a regular file".into(),
            ));
        }
        let odb = self
            .repo
            .odb()
            .map_err(|e| AgentError::Git(format!("Evidence object database unavailable: {e}")))?;
        let (size, kind) = odb
            .read_header(entry.id())
            .map_err(|e| AgentError::Git(format!("Evidence blob header unavailable: {e}")))?;
        if kind != git2::ObjectType::Blob || size as u64 > max_bytes {
            return Err(AgentError::Security(
                "evidence blob exceeds the configured size limit".into(),
            ));
        }
        let blob = self
            .repo
            .find_blob(entry.id())
            .map_err(|e| AgentError::Git(format!("Evidence blob unavailable: {e}")))?;
        String::from_utf8(blob.content().to_vec())
            .map_err(|_| AgentError::Security("evidence blob is not valid UTF-8".into()))
    }

    /// Retrieve the recent commit log.
    pub fn get_recent_commits(&self, limit: usize) -> Result<Vec<GitCommitInfo>> {
        let mut revwalk = match self.repo.revwalk() {
            Ok(r) => r,
            Err(_) => return Ok(Vec::new()),
        };

        if revwalk.push_head().is_err() {
            return Ok(Vec::new());
        }

        let mut commits = Vec::new();
        for id in revwalk.take(limit) {
            let oid = match id {
                Ok(o) => o,
                Err(_) => continue,
            };
            if let Ok(commit) = self.repo.find_commit(oid) {
                commits.push(commit_to_info(&commit));
            }
        }

        Ok(commits)
    }

    /// Files modified or staged in the working tree compared to HEAD.
    pub fn get_diff_files(&self) -> Result<Vec<String>> {
        let mut opts = StatusOptions::new();
        opts.include_untracked(false);
        opts.renames_head_to_index(true);
        opts.renames_index_to_workdir(true);

        let statuses = match self.repo.statuses(Some(&mut opts)) {
            Ok(statuses) => statuses,
            Err(e) if is_worktree_read_error(&e) => {
                return self.staged_diff_paths();
            }
            Err(e) => {
                return Err(AgentError::Git(format!(
                    "Failed to query diff statuses: {}",
                    e
                )))
            }
        };

        let mut diff_files = Vec::new();
        for entry in statuses.iter() {
            let status = entry.status();
            if is_tracked_change(status) {
                if let Some(p) = entry.path() {
                    diff_files.push(p.to_string());
                }
            }
        }
        Ok(diff_files)
    }

    fn staged_diff_paths(&self) -> Result<Vec<String>> {
        let head_tree = match self.repo.head() {
            Ok(head) => head.peel_to_tree().ok(),
            Err(_) => None,
        };
        let diff = self
            .repo
            .diff_tree_to_index(head_tree.as_ref(), None, None)
            .map_err(|e| AgentError::Git(format!("Failed to build staged diff: {}", e)))?;
        let mut paths = Vec::new();
        for delta in diff.deltas() {
            if let Some(p) = delta.new_file().path().or_else(|| delta.old_file().path()) {
                paths.push(p.to_string_lossy().to_string());
            }
        }
        Ok(paths)
    }

    fn collect_diff_hunks(
        diff: &git2::Diff<'_>,
    ) -> std::result::Result<Vec<FileDiffHunks>, git2::Error> {
        let file_hunks = std::cell::RefCell::new(Vec::<FileDiffHunks>::new());
        diff.foreach(
            &mut |delta, _| {
                let path = delta
                    .new_file()
                    .path()
                    .or_else(|| delta.old_file().path())
                    .map(|p| p.to_string_lossy().to_string())
                    .unwrap_or_default();

                let is_deleted = delta.status() == git2::Delta::Deleted;
                let is_new = delta.status() == git2::Delta::Added;

                file_hunks.borrow_mut().push(FileDiffHunks {
                    file_path: path,
                    is_deleted,
                    is_new,
                    hunks: Vec::new(),
                });
                true
            },
            None,
            Some(&mut |_, hunk| {
                let mut borrowed = file_hunks.borrow_mut();
                if let Some(last) = borrowed.last_mut() {
                    last.hunks.push(DiffHunk {
                        old_start: hunk.old_start() as usize,
                        old_lines: hunk.old_lines() as usize,
                        new_start: hunk.new_start() as usize,
                        new_lines: hunk.new_lines() as usize,
                    });
                }
                true
            }),
            None,
        )?;
        Ok(file_hunks.into_inner())
    }

    /// Retrieve hunk line ranges for all modified files in working tree vs HEAD.
    pub fn get_diff_hunks(&self) -> Result<Vec<FileDiffHunks>> {
        let head_tree = match self.repo.head() {
            Ok(head) => head.peel_to_tree().ok(),
            Err(_) => None,
        };

        let mut diff_opts = git2::DiffOptions::new();
        diff_opts.include_untracked(false);

        let diff = match self
            .repo
            .diff_tree_to_workdir_with_index(head_tree.as_ref(), Some(&mut diff_opts))
        {
            Ok(diff) => diff,
            Err(e) if is_worktree_read_error(&e) => {
                let staged = self
                    .repo
                    .diff_tree_to_index(head_tree.as_ref(), None, None)
                    .map_err(|err| {
                        AgentError::Git(format!("Failed to build staged diff: {}", err))
                    })?;
                return Self::collect_diff_hunks(&staged).map_err(|err| {
                    AgentError::Git(format!("Failed to iterate staged diff: {}", err))
                });
            }
            Err(e) => return Err(AgentError::Git(format!("Failed to build diff: {}", e))),
        };

        match Self::collect_diff_hunks(&diff) {
            Ok(hunks) => Ok(hunks),
            Err(e) if is_worktree_read_error(&e) => {
                let staged = self
                    .repo
                    .diff_tree_to_index(head_tree.as_ref(), None, None)
                    .map_err(|err| {
                        AgentError::Git(format!("Failed to build staged diff: {}", err))
                    })?;
                Self::collect_diff_hunks(&staged).map_err(|err| {
                    AgentError::Git(format!("Failed to iterate staged diff: {}", err))
                })
            }
            Err(e) => Err(AgentError::Git(format!("Failed to iterate diff: {}", e))),
        }
    }

    /// Paths added, modified, or deleted by one commit compared with its first parent.
    pub fn paths_touched_by_commit(&self, commit_id: &str) -> Result<Vec<String>> {
        let oid = git2::Oid::from_str(commit_id)
            .map_err(|e| AgentError::Git(format!("Invalid commit id: {}", e)))?;
        let commit = self
            .repo
            .find_commit(oid)
            .map_err(|e| AgentError::Git(format!("Commit not found: {}", e)))?;
        let new_tree = commit
            .tree()
            .map_err(|e| AgentError::Git(format!("Commit tree missing: {}", e)))?;
        let old_tree = commit.parent(0).ok().and_then(|parent| parent.tree().ok());
        let diff = self
            .repo
            .diff_tree_to_tree(old_tree.as_ref(), Some(&new_tree), None)
            .map_err(|e| AgentError::Git(format!("Commit diff failed: {}", e)))?;

        let mut paths = Vec::new();
        for delta in diff.deltas() {
            if let Some(path) = delta.new_file().path().or_else(|| delta.old_file().path()) {
                paths.push(path.to_string_lossy().to_string());
            }
        }
        Ok(paths)
    }

    /// Local branch short names, sorted.
    pub fn list_local_branches(&self) -> Result<Vec<String>> {
        let branches = self
            .repo
            .branches(Some(git2::BranchType::Local))
            .map_err(|err| AgentError::Git(format!("branch list failed: {err}")))?;
        let mut names = Vec::new();
        for branch in branches {
            let (branch, _) =
                branch.map_err(|err| AgentError::Git(format!("branch entry failed: {err}")))?;
            if let Some(name) = branch.name().ok().flatten() {
                names.push(name.to_string());
            }
        }
        names.sort();
        names.dedup();
        Ok(names)
    }

    /// Summary of one commit. The caller redacts author and summary before display.
    pub fn commit_info(&self, commit_id: &str) -> Result<GitCommitInfo> {
        let oid = git2::Oid::from_str(commit_id)
            .map_err(|err| AgentError::Git(format!("Invalid commit id: {err}")))?;
        let commit = self
            .repo
            .find_commit(oid)
            .map_err(|err| AgentError::Git(format!("Commit not found: {err}")))?;
        Ok(commit_to_info(&commit))
    }

    /// Recent commits whose tree entry for `relative_path` differs from their first parent.
    pub fn commits_touching(
        &self,
        relative_path: &str,
        limit: usize,
    ) -> Result<Vec<GitCommitInfo>> {
        if limit == 0 || relative_path.is_empty() {
            return Ok(Vec::new());
        }
        let target = Path::new(relative_path);
        let mut revwalk = match self.repo.revwalk() {
            Ok(r) => r,
            Err(_) => return Ok(Vec::new()),
        };
        if revwalk.push_head().is_err() {
            return Ok(Vec::new());
        }

        let mut matched = Vec::new();
        for id in revwalk.take(200) {
            if matched.len() >= limit {
                break;
            }
            let Ok(oid) = id else {
                continue;
            };
            let Ok(commit) = self.repo.find_commit(oid) else {
                continue;
            };
            let Ok(tree) = commit.tree() else {
                continue;
            };
            let cur_entry = tree.get_path(target).ok().map(|e| (e.id(), e.filemode()));
            let old_entry = commit
                .parent(0)
                .ok()
                .and_then(|parent| parent.tree().ok())
                .and_then(|ptree| ptree.get_path(target).ok().map(|e| (e.id(), e.filemode())));
            if cur_entry != old_entry {
                matched.push(commit_to_info(&commit));
            }
        }
        Ok(matched)
    }
}

fn commit_to_info(commit: &git2::Commit<'_>) -> GitCommitInfo {
    let hex = commit.id().to_string();
    let short_id = hex.chars().take(7).collect();
    let summary = commit.summary().unwrap_or("").to_string();
    let author = commit.author().name().unwrap_or("Unknown").to_string();
    let timestamp = commit.time().seconds();
    GitCommitInfo {
        id: hex,
        short_id,
        summary,
        author,
        timestamp,
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DiffHunk {
    pub old_start: usize,
    pub old_lines: usize,
    pub new_start: usize,
    pub new_lines: usize,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct FileDiffHunks {
    pub file_path: String,
    pub is_deleted: bool,
    pub is_new: bool,
    pub hunks: Vec<DiffHunk>,
}
