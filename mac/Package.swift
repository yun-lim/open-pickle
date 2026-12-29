// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "OpenPickle",
    platforms: [.macOS(.v15)],
    targets: [
        .target(name: "OpenPickleKit"),
        .executableTarget(name: "OpenPickle", dependencies: ["OpenPickleKit"]),
        .target(name: "FakeServer", dependencies: ["OpenPickleKit"], path: "Tests/FakeServer"),
        .testTarget(name: "OpenPickleKitTests", dependencies: ["OpenPickleKit", "FakeServer"]),
        .testTarget(name: "OpenPickleTests", dependencies: ["OpenPickle", "OpenPickleKit", "FakeServer"]),
    ]
)
