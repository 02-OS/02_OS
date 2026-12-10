pub mod approval;
pub mod datapoint;
pub mod db;
#[cfg(feature = "embeddings")]
pub mod embed;
pub mod evidence;
pub mod gc;
pub mod graph;
pub mod scanner;
pub mod schema;
pub mod search;

pub use approval::{admit_approval, ApprovalRequest, StoredApproval};
pub use datapoint::{InsertedPoint, NewDataPoint, PutPoint};
pub use db::{
    IndexDatabase, IndexStats, PendingConfirmation, ReferenceSummary, StoredActor,
    StoredEvidenceSummary, SymbolDepsResult, ToolTokenCount,
};
pub use evidence::{admit_evidence, digest_package, EvidenceIngest};
pub use gc::{gc_repos, GcReport};
pub use graph::{
    chunk_owner_path, commit_node_id, datapoint_file_path, file_node_id, name_node_id,
    session_node_id, symbol_node_id, GraphExportFormat, GraphNode,
};
pub use scanner::{FingerprintOutcome, RepoScanner, ScanOutcome, ScannedFile, UnreadablePath};
pub use search::{FtsSearcher, SearchResult};

/// Version string of the SQLite engine compiled into the runtime (`sqlite3_libversion`).
pub fn sqlite_version() -> &'static str {
    rusqlite::version()
}

/// Numeric version of the SQLite engine compiled into the runtime (`sqlite3_libversion_number`).
pub fn sqlite_version_number() -> i32 {
    rusqlite::version_number()
}

#[cfg(test)]
mod migrate_tests;
