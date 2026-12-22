// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "ParmanaMac",
    platforms: [
        .macOS(.v14)
    ],
    products: [
        .executable(name: "ParmanaMac", targets: ["ParmanaMac"])
    ],
    targets: [
        .executableTarget(
            name: "ParmanaMac",
            path: "Sources/ParmanaMac"
        )
    ]
)
