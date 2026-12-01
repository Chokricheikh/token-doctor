# Changelog

All notable changes to token-doctor are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
- License and author headers in every script.
- Links to the sibling projects in the README.

### Fixed
- The read guard no longer blocks images and PDFs. The Read tool shows them as media, so their byte size says nothing about token cost; a 5 MB screenshot was wrongly blocked as "~1.2M tokens".

### Changed
- CI skips Python 3.8 on `ubuntu-latest`, which no longer provides it. It is still tested on Windows.

## [0.1.0] - 2026-11-30

First release.

### Added
- `report`: a diagnosis of token use from local Claude Code transcripts, with exact totals from usage records (deduplicated), causes ranked by real cost (including tool results re-read on later calls), the most expensive sessions and subagents.
- PostToolUse squeeze of long build, test and install output through `updatedToolOutput`. The head, the tail and every error line are kept, the full log is saved, and commands are never rewritten.
- PreToolUse read guard for lockfiles, minified files, source maps and very large files.
- Pure-bash fast path, so the hooks stay cheap on every call.
- Commands `report`, `fix`, `stats` and `pause`.

[Unreleased]: https://github.com/Chokricheikh/token-doctor/compare/main...HEAD
[0.1.0]: https://github.com/Chokricheikh/token-doctor/commits/main
