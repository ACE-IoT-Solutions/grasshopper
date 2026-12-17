# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

Types of changes:
- Added for new features.
- Changed for changes in existing functionality.
- Deprecated for soon-to-be removed features.
- Removed for now removed features.
- Fixed for any bug fixes.
- Security in case of vulnerabilities.

## [0.3.13] - 2026-12-17

### Added

- Configurable persistent storage through `data_dir` or `GRASSHOPPER_DATA_DIR`, defaulting to `$VOLTTRON_HOME/grasshopper-data`.
- A standalone pre-removal legacy data migration command that preserves original files and conflicting versions.

### Fixed

- Call the synchronous scan wrapper directly and serialize the completed graph.
- Store FastAPI configuration and data paths in `app.state`, including upstream test fixtures.
- Initialize storage before starting the API or scheduling scans, and retain imported settings.
- Avoid importing unchanged legacy scans again after they have been uploaded or deleted.

## [0.3.12] - 2026-12-17

### Added

- Learn router next hops from routed I-Am replies and unsolicited router advertisements.
- Record supported BACnet services and object types in device graph metadata.

### Changed

- Reuse device enrichment and infrastructure probe results within each scan.
- Query learned routers once for network inventory when no advertisement supplies it.

### Fixed

- Preserve device, router, and BBMD roles, metadata, and graph references during discovery.
- Keep router endpoints with different UDP ports distinct and display infrastructure roles consistently.
- Publish built Python packages as release assets instead of repository files.
- Declare the DOMPurify dependency required by the frontend build.

## [0.3.2] - 2026-01-22

### Fixed

- Fixed compatibility with bacpypes3 main branch by using SimpleArgumentParser for proper defaults
- Fixed custom vendor ID support (non-999) by registering DeviceObject class with VendorInfo

### Changed

- Use bacpypes3.argparse.SimpleArgumentParser instead of vanilla argparse for Application creation

## [0.3.0]

### Added

- Added error handling for when a vendor ID is already registered in config 

### Changed

- Don't run services until configuration is complete

## [0.2.0] - 2025-08-01

### Added

- Required folder generation in agent-data upon agent statup
- Functionality to periodically upload ttl files to a remote server
- Docstrings for api routes

### Changed

- Moved Changelog to its own file and followed format as stated in [Keep a Changelog]
- Hid unused menu buttons

### Fixed

- Removed absolute routes to assets
- Fixed Fastapi csv route
- Removed quotes in network id column for excel export

## [0.1.1] - 2025-05-30

### Fixed

- Fixed github workflow errors by cleaning up code

## [0.1.0] - 2025-05-29

### Added

- Initial stable version for release


[unreleased]: https://github.com/ACE-IoT-Solutions/grasshopper/compare/v0.3.12-beta.20261217212050...develop
[0.3.13]: https://github.com/ACE-IoT-Solutions/grasshopper/releases?q=v0.3.13
[0.3.12]: https://github.com/ACE-IoT-Solutions/grasshopper/releases?q=v0.3.12
[0.1.1]: https://github.com/ACE-IoT-Solutions/grasshopper/compare/v0.1.1...v0.2.0
[0.1.1]: https://github.com/ACE-IoT-Solutions/grasshopper/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/ACE-IoT-Solutions/grasshopper/releases/tag/v0.1.0
