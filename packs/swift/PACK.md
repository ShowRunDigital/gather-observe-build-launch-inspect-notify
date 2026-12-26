---
name: "swift"
description: "Best-practice rules for writing and reviewing Swift packages, command-line tools and iOS apps: code that builds and tests without a device, safe handling of files and permissions, ARKit and LiDAR behind availability checks, no signing material or secrets in the repository, and the swift build, swift test and swift format gates. Load when building or reviewing any .swift, Package.swift or Xcode project. Not for Python or PowerShell."
updated: "2026-12-26"
---

# Pack: Swift

Status: starter pack, written 2026-12-26 from general Swift and iOS practice. The `swift` package commands were tried with Swift 6.4.2 on macOS; the `xcodebuild` command and the iOS and LiDAR rules have not been tried. The rules are a checklist, not a measured result.

## Shape of a project

1. Put the logic in a Swift package (`Sources/`, `Tests/`) that imports no UIKit, SwiftUI or ARKit. It builds and tests on a Mac in seconds. The app target is a thin layer over it.
2. Put each piece of hardware behind a protocol, with a fake that replays recorded or synthetic data. Tests use the fake.
3. A command-line tool returns a non-zero exit code on failure and writes errors to stderr. Anything that changes files has a `--dry-run` that prints what it would do and changes nothing.
4. Swift 6 language mode. Fix concurrency errors; do not silence them with `@unchecked Sendable` or `nonisolated(unsafe)` without saying why in a comment and in the report.

## Safe code

- No `!` force unwrap, `try!` or `as!` on anything that comes from a file, the network, a sensor or the user. No empty `catch`.
- Write files with `Data.write(to:options: .atomic)`. Check that a path is inside the directory you intend before deleting or overwriting.
- Secrets go in the Keychain or arrive at run time. Never in source, `Info.plist`, `.xcconfig`, `UserDefaults`, logs or test fixtures.
- Never commit certificates, `.p12` or `.mobileprovision` files, team identifiers or personal bundle identifiers. Use placeholders.
- A third-party dependency needs the brief's approval. Pin it and commit `Package.resolved`.

## iOS, ARKit and LiDAR

- LiDAR is on some iPhone and iPad models only, and the Simulator has none. Check before use: `ARWorldTrackingConfiguration.supportsFrameSemantics(.sceneDepth)` for depth, `ARWorldTrackingConfiguration.supportsSceneReconstruction(.mesh)` for meshes, `RoomCaptureSession.isSupported` for RoomPlan. An unsupported device gets a clear message, not a crash.
- Depth values are in metres. Read the confidence map and say how low-confidence points are treated. Lock a pixel buffer before reading it, unlock it on every path, and respect its bytes per row.
- Do not keep references to `ARFrame` objects; copy what you need. Keep heavy work off the main actor.
- Camera use needs `NSCameraUsageDescription` with a plain reason. Handle refusal.
- A scan can show the inside of a home and the people in it. Keep it on the device unless the user exports it, and never commit a real scan. Test fixtures are synthetic.
- Passing tests with a fake do not show the app works on a device. Report device behaviour as NOT VERIFIED until a person has run it; installing on a real device is a live run and needs the human's approval.

## Tests

- Test first. Swift Testing (`import Testing`, `@Test`, `#expect`) for new tests; XCTest where the project already uses it.
- Cover one failure path, an unsupported device (through the fake) and, for anything that changes files, that a dry run changes nothing.
- No real network, no real credentials, no writes outside a temporary directory.

## How to verify (commands)

- Format: keep a `.swift-format` file in the project root containing `{"version": 1, "lineLength": 120, "indentation": {"spaces": 4}}`. A new package needs one `swift format --in-place --recursive Package.swift Sources Tests` first. Then `swift format lint --strict --recursive Package.swift Sources Tests` must exit 0.
- Build: `swift build -Xswiftc -warnings-as-errors` exits 0.
- Tests: `swift test` exits 0 and reports more than zero tests. Run it after `swift build`: with only the command line tools, a clean `swift test` failed to find the Testing macros.
- App target (needs Xcode with its license accepted): `xcodebuild -scheme <name> -destination 'generic/platform=iOS' CODE_SIGNING_ALLOWED=NO build` exits 0. If only the command line tools are selected, set `DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer` for that command. If Xcode cannot run, report the app build as NOT VERIFIED; never skip it silently.
- Greps that must return nothing unless justified in the report: `grep -rnE 'try!|as!|@unchecked Sendable|nonisolated\(unsafe\)' Sources` and `grep -rnE 'BEGIN (RSA|EC|OPENSSH)? ?PRIVATE|DEVELOPMENT_TEAM = [A-Z0-9]{10}' .`
