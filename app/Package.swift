// swift-tools-version:5.9
import PackageDescription

let package = Package(
    name: "PodCut",
    platforms: [.macOS(.v14)],
    targets: [
        .executableTarget(name: "PodCut", path: "Sources/PodCut")
    ]
)
