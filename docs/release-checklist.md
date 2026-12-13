# Release checklist

Run these from a clean checkout before merging a release pull request. `PATH` starts with `/usr/bin:/bin`.

```bash
cargo fmt --check --manifest-path components/02-agent/Cargo.toml
cargo clippy --offline --locked --workspace --all-targets --manifest-path components/02-agent/Cargo.toml -- -D warnings
cargo test --locked --workspace --manifest-path components/02-agent/Cargo.toml
cargo build --locked --workspace --manifest-path components/02-agent/Cargo.toml
AGENT_BINARY=components/02-agent/target/debug/02 python3 -m unittest discover -s scripts/tests
```

`cargo test` does not leave `target/debug/02`. The Python suite needs the binary from `cargo build`.

## Timing samples

`indexing_and_ranking_skeleton` and `benchmark_budget_pruning` stay ignored. They are not a release gate. The bounded check that does run is `efficiency_and_recall_are_bounded`. Do not remove `#[ignore]` from the two timing tests to make a release look faster or slower.

## Image

- Confirm free space with `df -BG` before `./build.sh`. Skip the build when less than 40 GiB is free, and write down the number, the device, and that the build did not run.
- Do not delete the ISOs dated `2026.09.26`, `2026.10.01`, or `2026.10.06`.
- Do not boot an image as part of this checklist unless a machine is actually reserved for it. Record boot-not-run when it was not booted.
- Do not publish a boot-time measurement from this checklist.
- `.github/workflows/image.yml` is `workflow_dispatch` only. A pull request must not start an image build.
- `scripts/release.sh` tags and uploads. Do not pass `--force-tag` unless the intent is to replace an existing tag. This run did not invoke `scripts/release.sh`.
- A published sha256 sidecar is optional. When the file exists it must match the ISO digest and the ISO name.

## Appearance and network

- The Capitaine string stays `capitaine-cursors` in the dconf defaults and the GTK settings.
- `02-zero-portal@02os` stays the shell motion. Do not retune it in a release that is not about that motion.
- Do not change DNS or MX for `02os.xyz`.
- Do not add telemetry or a mandatory account.

## Login video regression [#197](https://github.com/02-OS/02_OS/issues/197)

Use a disposable **installed** VM with a snapshot and console access, then a reserved AMD test machine. The live image can skip the greeter. Keep the video disabled on working machines until this check passes.

1. Record both the Appearance and OS revisions and the rebuilt ISO SHA-256. Confirm black and PNG sign-in, the 02 reveal and an independent Super+L selection.
2. Follow the synthetic 18.25-second WebM recipe in #197. Test **Login Screen → Video** and **Same as Lock Screen → Apply to Login** separately, including cancelling administrator approval. Accept 20 seconds and reject 20.2 seconds without replacing the last valid selection.
3. Cold boot with the approved clip and a fresh greeter cache. Confirm visible motion behind the native prompt, silent playback and immediate keyboard input. Sign in while the video loads. Confirm the active user session is Wayland. Log out, watch two loops and sign in again. Check that the greeter decoder exits. Include an existing WebM selection on upgrade.
4. On the disposable VM, test absent or corrupt media and a stalled decoder. Confirm the prompt remains usable on black, including after a monitor change. Check that the greeter extensions still load on the following boot.
5. Record the two successful desktop logins and sanitized logs in [#191](https://github.com/02-OS/02_OS/issues/191). Keep #197 open until the rebuilt image passes.

## Scope that stays open

A green checklist does not close the foundation contract C1–C8. It does not prove a live GNOME Shell 51 session. It does not prove a booted ISO.
