// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "OpenPickle",
    platforms: [.macOS(.v15)],
    targets: [
        .target(name: "OpenPickleKit"),
        .executableTarget(name: "OpenPickle", dependencies: ["OpenPickleKit"]),
        .testTarget(name: "OpenPickleKitTests", dependencies: ["OpenPickleKit"]),
        .testTarget(name: "OpenPickleTests", dependencies: ["OpenPickle", "OpenPickleKit"]),
    ]
)
