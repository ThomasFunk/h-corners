# Changelog

All notable changes to this project will be documented in this file.

The format is based on Keep a Changelog.

## Release Notes

`0.1.0` is the first tagged project baseline.
`0.2.0` introduces optional IPC relay integration with `nsd`.

## [Unreleased]

- No unreleased changes yet.

## [0.2.0] - 2026-03-21

### Added
- Optional `nsd` relay support in `hcorners.py`:
  - corner triggers can be sent to `nsd` over the Unix Domain Socket instead of being executed locally.
  - new `[Daemon]` config section with `enabled`, `socket_path`, `relay_action`, and `fallback_to_local_command`.
- IPC test coverage for relay/client behavior in `tests/test_ipc_client.py`.

### Changed
- Corner trigger execution now supports relay-first behavior with optional local fallback when `nsd` is unavailable.

### Documentation
- README extended with IPC relay configuration and examples.
- Added TODO entry for IPC relay integration and marked it done.

## [0.1.1] - 2026-03-08

### Changed
- Track the `.vscode/` folder in the repository to reduce setup/documentation overhead.
- Simplified debug launch environment in `.vscode/launch.json` by removing user-specific Wayland path/socket values.

### Removed
- Removed unnecessary `.vscode/tasks.json` from the repository setup.

### Documentation
- Added a `Development` section to the README with a practical local workflow and quick checks.
- Added a short work-in-progress note to the README introduction.

## [0.1.0] - 2026-03-08

### Added
- Full Wayland-only runtime path using `wl_compositor`, `wl_shm`, and `zwlr_layer_shell_v1`.
- Corner wave rendering via shared memory buffers and Cairo.
- Runtime logging to file with tee behavior (`-l/--log`) and optional verbose mode (`--verbose` / `[Global].verbose`).
- Configurable `hit_size` fallback to improve corner hit reliability on very small corner sizes.
- Configurable warning color behavior before trigger (`warning_color`, `warning_threshold`).

### Changed
- Switched hot-corner input handling to a full-screen input surface with corner-region detection for more consistent behavior across compositors/nested sessions.
- Updated default launch flow to use explicit config path support (`-c/--config`) and project-local defaults.
- Standardized user-facing text and docs in English.

### Fixed
- Resolved virtual environment interpreter path mismatch in editor/debug setup (`venv` vs `.venv`).
- Removed GI Cairo typelib import issue from runtime path.
- Improved Wayland socket probing/fallback behavior and startup diagnostics.
- Corrected wave behavior to stop after trigger and show warning color shortly before execution.

### Removed
- Removed GTK/GI runtime dependency from the active application path.
- Removed `PyGObject` from Python requirements.
- Removed GTK/GObject-Introspection related installation and troubleshooting steps from docs.

### Documentation
- Reworked installation instructions to be distro-neutral.
- Added troubleshooting and quick-check sections for Python/Cairo/Wayland validation.
- Documented key config options (`hit_size`, `verbose`) and verbose startup usage.

