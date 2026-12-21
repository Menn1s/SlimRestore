// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "iPhoneBackupSlicer",
    platforms: [
        .macOS(.v14)
    ],
    products: [
        .executable(name: "iPhoneBackupSlicer", targets: ["iPhoneBackupSlicer"])
    ],
    targets: [
        .executableTarget(
            name: "iPhoneBackupSlicer",
            path: "Sources",
            swiftSettings: [
                .swiftLanguageMode(.v5)
            ]
        )
    ]
)
