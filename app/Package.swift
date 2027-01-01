// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "SlimRestore",
    platforms: [
        .macOS(.v14)
    ],
    products: [
        .executable(name: "SlimRestore", targets: ["SlimRestore"])
    ],
    targets: [
        .executableTarget(
            name: "SlimRestore",
            path: "Sources",
            swiftSettings: [
                .swiftLanguageMode(.v5)
            ]
        )
    ]
)
