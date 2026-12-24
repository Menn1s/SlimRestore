import SwiftUI

struct ContentView: View {
    @EnvironmentObject var state: AppState

    var body: some View {
        NavigationSplitView {
            SidebarView()
                .navigationSplitViewColumnWidth(min: 220, ideal: 245, max: 280)
        } detail: {
            VStack(spacing: 0) {
                if let err = state.errorBanner {
                    ErrorBannerView(message: err) {
                        state.errorBanner = nil
                    }
                }

                Group {
                    switch state.currentStep {
                    case .connectAndBackup:
                        ConnectAndBackupView()
                    case .inspectAndSelect:
                        InspectAndSelectView()
                    case .buildAndVerify:
                        BuildAndVerifyView()
                    case .wipeAndRestore:
                        WipeAndRestoreView()
                    }
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)

                Divider()
                BottomStatusBar()
            }
        }
        .task {
            await state.refreshAll()
        }
        .sheet(isPresented: $state.showEncryptionSheet) {
            EncryptionPasswordSheet()
                .environmentObject(state)
        }
        .sheet(isPresented: $state.showPasswordPromptSheet) {
            UnlockBackupPasswordSheet()
                .environmentObject(state)
        }
    }
}

// MARK: - Sidebar

private struct SidebarView: View {
    @EnvironmentObject var state: AppState

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 8) {
                    Image(systemName: "scissors.badge.ellipsis")
                        .font(.title2)
                        .foregroundStyle(.tint)
                    Text("Backup Slicer")
                        .font(.headline)
                }
                Text("Selective iPhone Migration • v\(Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "0.2.0")")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
            .padding()

            List(WizardStep.allCases, selection: $state.currentStep) { step in
                HStack(spacing: 10) {
                    Image(systemName: step.icon)
                        .frame(width: 20)
                        .foregroundStyle(isCompleted(step) ? Color.green : Color.accentColor)
                    Text(step.title)
                        .font(.subheadline)
                    Spacer()
                    if isCompleted(step) {
                        Image(systemName: "checkmark.circle.fill")
                            .foregroundStyle(.green)
                            .font(.caption)
                    }
                }
                .padding(.vertical, 4)
                .tag(step)
            }
            .listStyle(.sidebar)

            Divider()

            VStack(alignment: .leading, spacing: 6) {
                if let dev = state.selectedDevice {
                    Label(dev.deviceName, systemImage: "iphone")
                        .font(.caption.bold())
                        .lineLimit(1)
                    Text("\(dev.modelName) • iOS \(dev.productVersion)")
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                    HStack(spacing: 4) {
                        Circle()
                            .fill(dev.willEncrypt ? Color.green : Color.orange)
                            .frame(width: 7, height: 7)
                        Text(dev.willEncrypt ? "Encrypted Backups ON" : "Encryption OFF")
                            .font(.caption2)
                            .foregroundStyle(.secondary)
                    }
                } else {
                    Label("No iPhone Connected", systemImage: "cable.connector.slash")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
            }
            .padding(12)
        }
    }

    private func isCompleted(_ step: WizardStep) -> Bool {
        switch step {
        case .connectAndBackup: return !state.selectedBackupPath.isEmpty
        case .inspectAndSelect: return state.analysis != nil
        case .buildAndVerify: return state.pruneResult?.verification.passed == true
        case .wipeAndRestore: return state.restoreCompleted
        }
    }
}

// MARK: - Step 1: Connect & Back Up

private struct ConnectAndBackupView: View {
    @EnvironmentObject var state: AppState

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                HeaderBlock(
                    title: "Connect Your iPhone & Take a Full Backup",
                    subtitle: "We never alter your original backup. Enable encrypted backups first if you want Keychain, Apple Passwords, and Wi-Fi passwords."
                )
                usbDeviceGroup
                existingBackupsGroup
            }
            .padding(24)
        }
    }

    private var usbDeviceGroup: some View {
        GroupBox {
            VStack(alignment: .leading, spacing: 12) {
                HStack {
                    Label("Connected iPhone (USB)", systemImage: "iphone.gen3")
                        .font(.headline)
                    Spacer()
                    Button {
                        Task { await state.refreshDevices() }
                    } label: {
                        Label("Refresh", systemImage: "arrow.clockwise")
                    }
                    .disabled(state.isBusy)
                }

                if state.devices.isEmpty {
                    HStack(spacing: 12) {
                        Image(systemName: "cable.connector")
                            .font(.title2)
                            .foregroundStyle(.secondary)
                        VStack(alignment: .leading, spacing: 2) {
                            Text("No iPhone detected over USB")
                                .font(.subheadline.bold())
                            Text("Plug in your iPhone 16 Pro with a USB-C cable, unlock it, and tap Trust This Computer.")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                        }
                    }
                    .padding(.vertical, 6)
                } else {
                    ForEach(state.devices) { dev in
                        DeviceRowCard(device: dev, isSelected: state.selectedDevice?.udid == dev.udid)
                            .onTapGesture { state.selectedDeviceUDID = dev.udid }
                    }

                    if let dev = state.selectedDevice, dev.error == nil {
                        Divider()
                        HStack(spacing: 12) {
                            VStack(alignment: .leading, spacing: 2) {
                                Text("Backup Destination Folder")
                                    .font(.caption.bold())
                                Text(state.backupRootPath)
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                                    .lineLimit(1)
                                    .truncationMode(.middle)
                            }
                            Spacer()
                            Button("Change Folder…") {
                                if let picked = state.chooseFolder(title: "Choose Backup Root Folder", initialPath: state.backupRootPath) {
                                    state.backupRootPath = picked
                                }
                            }
                            .disabled(state.isBusy)
                        }

                        HStack(spacing: 12) {
                            Button {
                                state.showEncryptionSheet = true
                            } label: {
                                Label(
                                    dev.willEncrypt ? "Change Backup Password…" : "Enable Encrypted Backup (For Keychain & Wi-Fi)…",
                                    systemImage: dev.willEncrypt ? "lock.fill" : "lock.open"
                                )
                            }
                            .disabled(state.isBusy)

                            Spacer()

                            Button {
                                Task { await state.startFullBackup() }
                            } label: {
                                Label("Start Full Backup", systemImage: "externaldrive.badge.plus")
                            }
                            .buttonStyle(.borderedProminent)
                            .disabled(state.isBusy)
                        }

                        if !dev.willEncrypt {
                            Label(
                                "Encryption is currently OFF. Turn it ON above before backing up so Apple includes Keychain, Wi-Fi passwords, and Health data.",
                                systemImage: "exclamationmark.triangle.fill"
                            )
                            .font(.caption)
                            .foregroundStyle(.orange)
                        }
                    }
                }
            }
            .padding(6)
        }
    }

    private var existingBackupsGroup: some View {
        GroupBox {
            VStack(alignment: .leading, spacing: 12) {
                HStack {
                    Label("Or Pick an Existing Local Backup", systemImage: "folder.fill")
                        .font(.headline)
                    Spacer()
                    Button("Browse Folder…") {
                        if let picked = state.chooseFolder(title: "Select an iOS Backup Folder (containing Manifest.db)", initialPath: state.backupRootPath) {
                            state.selectedBackupPath = picked
                            state.suggestPrunedOutputPath(for: picked)
                        }
                    }
                    .disabled(state.isBusy)

                    Button {
                        Task { await state.refreshLocalBackups() }
                    } label: {
                        Image(systemName: "arrow.clockwise")
                    }
                    .disabled(state.isBusy)
                }

                if state.discoveredBackups.isEmpty {
                    Text("No existing Finder backups found in ~/Library/Application Support/MobileSync/Backup/.")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                } else {
                    ForEach(state.discoveredBackups) { bk in
                        BackupRowView(
                            backup: bk,
                            isSelected: state.selectedBackupPath == bk.path
                        )
                        .onTapGesture {
                            state.selectedBackupPath = bk.path
                            state.suggestPrunedOutputPath(for: bk.path)
                        }
                    }
                }

                if !state.selectedBackupPath.isEmpty {
                    Divider()
                    HStack {
                        Text("Selected: \(state.selectedBackupPath)")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                            .lineLimit(1)
                            .truncationMode(.middle)
                        Spacer()
                        Button {
                            Task { await state.analyzeSelectedBackup() }
                        } label: {
                            Label("Inspect & Pick Slices →", systemImage: "magnifyingglass")
                        }
                        .buttonStyle(.borderedProminent)
                        .disabled(state.isBusy)
                    }
                }
            }
            .padding(6)
        }
    }
}

private struct BackupRowView: View {
    let backup: BackupSummary
    let isSelected: Bool

    var body: some View {
        HStack {
            Image(systemName: isSelected ? "checkmark.circle.fill" : "circle")
                .foregroundStyle(isSelected ? Color.accentColor : Color.secondary)
            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 6) {
                    Text(backup.deviceName)
                        .font(.subheadline.bold())
                    Text("iOS \(backup.productVersion)")
                        .font(.caption)
                        .padding(.horizontal, 6)
                        .padding(.vertical, 2)
                        .background(.quaternary, in: Capsule())
                    if backup.isEncrypted {
                        Label("Encrypted", systemImage: "lock.fill")
                            .font(.caption2)
                            .foregroundStyle(.green)
                    } else {
                        Text("Unencrypted")
                            .font(.caption2)
                            .foregroundStyle(.secondary)
                    }
                }
                Text("\(Formatters.isoDate(backup.lastBackupDate)) • \(backup.path)")
                    .font(.caption2)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
                    .truncationMode(.middle)
            }
            Spacer()
        }
        .padding(8)
        .background(
            RoundedRectangle(cornerRadius: 8)
                .fill(isSelected ? Color.accentColor.opacity(0.12) : Color.clear)
        )
        .contentShape(Rectangle())
    }
}

private struct DeviceRowCard: View {
    let device: ConnectedDevice
    let isSelected: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Image(systemName: "iphone.gen3")
                    .font(.title2)
                    .foregroundStyle(device.error == nil ? Color.accentColor : Color.orange)
                VStack(alignment: .leading, spacing: 2) {
                    HStack(spacing: 8) {
                        Text(device.deviceName)
                            .font(.subheadline.bold())
                        Text("\(device.modelName) • iOS \(device.productVersion)")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                    Text("UDID: \(device.udid)")
                        .font(.caption2.monospaced())
                        .foregroundStyle(.secondary)
                }
                Spacer()
                if device.willEncrypt {
                    Label("Encrypted", systemImage: "lock.fill")
                        .font(.caption.bold())
                        .foregroundStyle(.green)
                        .padding(.horizontal, 8)
                        .padding(.vertical, 4)
                        .background(Color.green.opacity(0.12), in: Capsule())
                } else {
                    Label("Not Encrypted", systemImage: "lock.open")
                        .font(.caption.bold())
                        .foregroundStyle(.orange)
                        .padding(.horizontal, 8)
                        .padding(.vertical, 4)
                        .background(Color.orange.opacity(0.12), in: Capsule())
                }
            }

            if let err = device.error {
                Text(err)
                    .font(.caption)
                    .foregroundStyle(.red)
            } else if device.totalDataBytes > 0 {
                VStack(alignment: .leading, spacing: 4) {
                    ProgressView(value: device.usedFraction)
                        .tint(device.usedFraction > 0.9 ? .red : (device.usedFraction > 0.75 ? .orange : .accentColor))
                    HStack {
                        Text("Used: \(Formatters.bytes(device.usedDataBytes)) of \(Formatters.bytes(device.totalDataBytes))")
                            .font(.caption2)
                            .foregroundStyle(.secondary)
                        Spacer()
                        Text("Free: \(Formatters.bytes(device.availableDataBytes))")
                            .font(.caption2.bold())
                            .foregroundStyle(device.usedFraction > 0.9 ? .red : .secondary)
                    }
                }
            }
        }
        .padding(10)
        .background(
            RoundedRectangle(cornerRadius: 10)
                .fill(isSelected ? Color.accentColor.opacity(0.08) : Color.secondary.opacity(0.05))
        )
    }
}

// MARK: - Step 2: Inspect & Select Slices

private struct InspectAndSelectView: View {
    @EnvironmentObject var state: AppState

    var body: some View {
        if let report = state.analysis {
            ScrollView {
                VStack(alignment: .leading, spacing: 20) {
                    HeaderBlock(
                        title: state.operationMode == .inPlaceShrink
                            ? "In-Place iMessage Shrink (No Wipe)"
                            : "Choose Exactly What Moves Over",
                        subtitle: state.operationMode == .inPlaceShrink
                            ? "Keeps your entire iPhone as-is (Photos, apps, settings, Face ID) and overwrites stripped iMessage images/videos with 0-byte files + a cleaned sms.db."
                            : "Everything unchecked stays behind so your iPhone starts fresh without accumulated System Data, caches, or app bloat."
                    )

                    // Mode Switcher
                    GroupBox {
                        VStack(alignment: .leading, spacing: 8) {
                            Picker("Workflow Mode", selection: $state.operationMode) {
                                ForEach(OperationMode.allCases) { mode in
                                    Text(mode.title).tag(mode)
                                }
                            }
                            .pickerStyle(.segmented)
                            .onChange(of: state.operationMode) { _, newMode in
                                if newMode == .inPlaceShrink && !state.stripIMessageImages && !state.stripIMessageVideos {
                                    state.stripIMessageImages = true
                                    state.preserveIMessageStickers = true
                                    state.deleteEmptyMediaMessages = true
                                }
                            }
                        }
                        .padding(4)
                    }

                    if state.operationMode == .inPlaceShrink {
                        IMessageCleanerCard(media: report.imessageMedia)

                        GroupBox {
                            Toggle(isOn: $state.preserveLayoutSettingsInPlace) {
                                VStack(alignment: .leading, spacing: 2) {
                                    Text("Preserve Home Screen app locations, folders, widgets & iOS settings")
                                        .font(.subheadline.bold())
                                    Text("Includes IconState.plist, SpringBoard, widgets, wallpapers, Focus modes & preferences (~a few MB) so iOS Partial Setup keeps your layout intact.")
                                        .font(.caption)
                                        .foregroundStyle(.secondary)
                                }
                            }
                            .padding(6)
                        }

                        HStack {
                            Button("← Back") { state.currentStep = .connectAndBackup }
                            Spacer()
                            Button {
                                state.currentStep = .buildAndVerify
                            } label: {
                                Label("Continue to Build In-Place Patch →", systemImage: "scissors")
                            }
                            .buttonStyle(.borderedProminent)
                            .disabled(!state.stripIMessageImages && !state.stripIMessageVideos)
                        }
                    } else {

                    // Storage Savings Summary Bar
                    GroupBox {
                        VStack(alignment: .leading, spacing: 10) {
                            HStack {
                                VStack(alignment: .leading, spacing: 2) {
                                    Text("Keeping")
                                        .font(.caption)
                                        .foregroundStyle(.secondary)
                                    Text(Formatters.bytes(state.estimatedSelectedBytes))
                                        .font(.title2.bold())
                                        .foregroundStyle(Color.accentColor)
                                }
                                Spacer()
                                VStack(alignment: .trailing, spacing: 2) {
                                    Text("Leaving Behind (Fresh Start Savings)")
                                        .font(.caption)
                                        .foregroundStyle(.secondary)
                                    Text(Formatters.bytes(state.estimatedReclaimedBytes))
                                        .font(.title2.bold())
                                        .foregroundStyle(.green)
                                }
                            }

                            let keepRatio = report.totalBytes > 0
                                ? Double(state.estimatedSelectedBytes) / Double(report.totalBytes)
                                : 0
                            GeometryReader { geo in
                                ZStack(alignment: .leading) {
                                    Capsule().fill(Color.green.opacity(0.25))
                                    Capsule().fill(Color.accentColor)
                                        .frame(width: max(8, geo.size.width * keepRatio))
                                }
                            }
                            .frame(height: 10)

                            VStack(alignment: .leading, spacing: 8) {
                                Text("Quick Presets (hover any button for details):")
                                    .font(.caption.bold())
                                    .foregroundStyle(.secondary)

                                HStack(spacing: 8) {
                                    Button("All Core Data (No iMessage Images) ★") {
                                        state.applyPresetAllCoreNoIMessageImages()
                                    }
                                    .controlSize(.small)
                                    .buttonStyle(.borderedProminent)
                                    .fixedSize(horizontal: true, vertical: false)
                                    .help("Selects Photos, Messages (with ALL iMessage images stripped & stickers/texts preserved), Home Screen icon layout & safe settings (no PosterBoard/wallpaper files), Keychain, Wi-Fi/Bluetooth, Contacts, Call History, Health, Calendars, Voice Memos, Safari & Wallet. Leaves Local Notes unchecked for iCloud.")

                                    Button("Photos + Messages + Keychain & Wi-Fi") {
                                        state.applyPresetPhotosMessagesKeychainWifi()
                                    }
                                    .controlSize(.small)
                                    .fixedSize(horizontal: true, vertical: false)
                                    .help("Minimal clean slate: keeps Photos & Videos, full Messages (with attachments), Keychain/Passwords, Wi-Fi/Bluetooth, and Contacts while starting Settings & Apps fresh.")

                                    Spacer()
                                }

                                HStack(spacing: 8) {
                                    Button("Photos + Messages Only") {
                                        state.applyPresetPhotosMessagesOnly()
                                    }
                                    .controlSize(.small)
                                    .fixedSize(horizontal: true, vertical: false)
                                    .help("Bare minimum: keeps only Photos & Videos and Messages; starts everything else from scratch.")

                                    Button("Layout & Settings Only") {
                                        state.applyPresetLayoutAndSettingsOnly()
                                    }
                                    .controlSize(.small)
                                    .fixedSize(horizontal: true, vertical: false)
                                    .help("Selects only Home Screen icon layout (IconState.plist), safe iOS preferences (excluding PosterBoard/wallpapers), and Wi-Fi/Bluetooth.")

                                    Spacer()

                                    Toggle("Include regenerable photo thumbnails", isOn: $state.includePhotoThumbnails)
                                        .controlSize(.small)
                                        .help("Off by default to save space — iOS automatically regenerates PhotoData/Thumbnails cleanly on its own.")
                                        .onChange(of: state.includePhotoThumbnails) { _, _ in
                                            Task { await state.analyzeSelectedBackup() }
                                        }
                                }
                            }
                        }
                        .padding(6)
                    }

                    // Core Data Slices
                    GroupBox {
                        VStack(alignment: .leading, spacing: 10) {
                            HStack {
                                Label("Core iPhone Data", systemImage: "square.grid.2x2.fill")
                                    .font(.headline)
                                Spacer()
                                Text("System Bloat Excluded Automatically: \(Formatters.bytes(report.systemBloat.totalBytes)) (\(report.systemBloat.fileCount) files)")
                                    .font(.caption)
                                    .foregroundStyle(.green)
                            }

                            ForEach(report.slices) { slice in
                                let disabled = slice.requiresEncryption && !report.summary.isEncrypted
                                let isOn = Binding<Bool>(
                                    get: { state.selectedSliceIDs.contains(slice.id) },
                                    set: { checked in
                                        if checked {
                                            state.selectedSliceIDs.insert(slice.id)
                                        } else {
                                            state.selectedSliceIDs.remove(slice.id)
                                        }
                                    }
                                )

                                HStack(alignment: .top, spacing: 12) {
                                    Toggle("", isOn: isOn)
                                        .labelsHidden()
                                        .disabled(disabled)
                                        .padding(.top, 2)

                                    Image(systemName: slice.icon)
                                        .frame(width: 22)
                                        .foregroundStyle(disabled ? Color.secondary : Color.accentColor)
                                        .padding(.top, 2)

                                    VStack(alignment: .leading, spacing: 2) {
                                        HStack(spacing: 6) {
                                            Text(slice.title)
                                                .font(.subheadline.bold())
                                                .foregroundStyle(disabled ? .secondary : .primary)
                                            if slice.requiresEncryption {
                                                Label(
                                                    report.summary.isEncrypted ? "Encrypted" : "Needs Encrypted Backup",
                                                    systemImage: "lock.fill"
                                                )
                                                .font(.caption2)
                                                .foregroundStyle(report.summary.isEncrypted ? .green : .orange)
                                            }
                                        }
                                        Text(slice.subtitle)
                                            .font(.caption)
                                            .foregroundStyle(.secondary)
                                        if !slice.notes.isEmpty {
                                            Text(slice.notes)
                                                .font(.caption2)
                                                .foregroundStyle(.secondary.opacity(0.85))
                                        }
                                    }

                                    Spacer()

                                    VStack(alignment: .trailing, spacing: 2) {
                                        Text(Formatters.bytes(slice.totalBytes))
                                            .font(.subheadline.monospacedDigit().bold())
                                        Text("\(slice.fileCount) files")
                                            .font(.caption2)
                                            .foregroundStyle(.secondary)
                                    }
                                }
                                .padding(.vertical, 4)
                                Divider()
                            }
                        }
                        .padding(6)
                    }

                    // iMessage Media Cleaner (Mass-delete images/videos while preserving texts & stickers)
                    if state.selectedSliceIDs.contains("messages") {
                        IMessageCleanerCard(media: report.imessageMedia)
                    }

                    // Third-Party Apps (Optional Cherry-Pick)
                    GroupBox {
                        VStack(alignment: .leading, spacing: 10) {
                            HStack(spacing: 8) {
                                Label("Third-Party Apps", systemImage: "app.badge.checkmark")
                                    .font(.headline)
                                Text("\(state.selectedAppBundleIDs.count) / \(report.apps.count) selected")
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                                    .padding(.horizontal, 6)
                                    .padding(.vertical, 2)
                                    .background(.quaternary, in: Capsule())
                                Spacer()
                                Button("Select All") {
                                    state.selectAllFilteredApps()
                                }
                                .controlSize(.small)
                                .fixedSize(horizontal: true, vertical: false)
                                .help("Select all apps currently shown in the list below (auto-reinstalls them from the App Store with their backed-up data after restore).")
                                .disabled(state.filteredApps.isEmpty)

                                Button("Deselect All") {
                                    state.deselectAllFilteredApps()
                                }
                                .controlSize(.small)
                                .fixedSize(horizontal: true, vertical: false)
                                .help("Uncheck all apps currently shown in the list below.")
                                .disabled(state.selectedAppBundleIDs.isEmpty)

                                TextField("Filter apps…", text: $state.appSearchText)
                                    .textFieldStyle(.roundedBorder)
                                    .frame(width: 200)
                            }

                            if state.filteredApps.isEmpty {
                                Text("No third-party apps found in this backup.")
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            } else {
                                LazyVStack(spacing: 0) {
                                    ForEach(state.filteredApps) { app in
                                        let isOn = Binding<Bool>(
                                            get: { state.selectedAppBundleIDs.contains(app.bundleId) },
                                            set: { checked in
                                                if checked {
                                                    state.selectedAppBundleIDs.insert(app.bundleId)
                                                } else {
                                                    state.selectedAppBundleIDs.remove(app.bundleId)
                                                }
                                            }
                                        )
                                        HStack {
                                            Toggle("", isOn: isOn)
                                                .labelsHidden()
                                            VStack(alignment: .leading, spacing: 1) {
                                                Text(app.displayName)
                                                    .font(.subheadline)
                                                Text(app.bundleId)
                                                    .font(.caption2.monospaced())
                                                    .foregroundStyle(.secondary)
                                            }
                                            Spacer()
                                            Text(Formatters.bytes(app.totalBytes))
                                                .font(.caption.monospacedDigit().bold())
                                                .foregroundStyle(.secondary)
                                        }
                                        .padding(.vertical, 5)
                                        Divider()
                                    }
                                }
                            }
                        }
                        .padding(6)
                    }

                    HStack {
                        Button("← Back") { state.currentStep = .connectAndBackup }
                        Spacer()
                        Button {
                            state.currentStep = .buildAndVerify
                        } label: {
                            Label("Continue to Build Pruned Backup →", systemImage: "scissors")
                        }
                        .buttonStyle(.borderedProminent)
                        .disabled(state.selectedSliceIDs.isEmpty && state.selectedAppBundleIDs.isEmpty)
                    }
                    } // end else cleanSlate
                }
                .padding(24)
            }
        } else {
            VStack(spacing: 14) {
                Image(systemName: "magnifyingglass.circle")
                    .font(.system(size: 44))
                    .foregroundStyle(.secondary)
                Text("No Backup Analyzed Yet")
                    .font(.headline)
                Text("Go to Step 1 to connect your iPhone and take a backup, or choose an existing backup folder.")
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
                Button("Go to Step 1") { state.currentStep = .connectAndBackup }
                    .buttonStyle(.borderedProminent)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }
}

private struct IMessageCleanerCard: View {
    @EnvironmentObject var state: AppState
    let media: IMessageMediaStats?

    var body: some View {
        GroupBox {
            VStack(alignment: .leading, spacing: 10) {
                HStack {
                    Label("iMessage Media Cleaner (Keep Texts & Stickers)", systemImage: "photo.badge.minus")
                        .font(.headline)
                    Spacer()
                    if state.estimatedIMessageMediaSavings > 0 {
                        Text("Extra Savings: \(Formatters.bytes(state.estimatedIMessageMediaSavings))")
                            .font(.caption.bold())
                            .foregroundStyle(.green)
                    }
                }

                if let im = media {
                    Text(
                        "Found \(im.totalMessages) messages • " +
                        "\(im.imageCount) images (\(Formatters.bytes(im.imageBytes))) • " +
                        "\(im.videoCount) videos (\(Formatters.bytes(im.videoBytes))) • " +
                        "\(im.stickerCount) stickers (\(Formatters.bytes(im.stickerBytes)))"
                    )
                    .font(.caption)
                    .foregroundStyle(.secondary)

                    Divider()

                    Toggle(isOn: $state.stripIMessageImages) {
                        HStack {
                            VStack(alignment: .leading, spacing: 1) {
                                Text("Delete ALL images in iMessage")
                                    .font(.subheadline.bold())
                                Text("Removes \(im.imageCount) photo attachments (\(im.imageOnlyMessages) photo-only bubbles, \(im.mixedTextImageMessages) mixed text+photo messages keep their text).")
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                            Spacer()
                            Text(Formatters.bytes(im.imageBytes))
                                .font(.subheadline.monospacedDigit().bold())
                                .foregroundStyle(state.stripIMessageImages ? Color.green : Color.secondary)
                        }
                    }

                    Toggle(isOn: $state.stripIMessageVideos) {
                        HStack {
                            VStack(alignment: .leading, spacing: 1) {
                                Text("Also delete ALL videos in iMessage")
                                    .font(.subheadline.bold())
                                Text("Removes \(im.videoCount) video attachments (.mov, .mp4) from chats.")
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                            Spacer()
                            Text(Formatters.bytes(im.videoBytes))
                                .font(.subheadline.monospacedDigit().bold())
                                .foregroundStyle(state.stripIMessageVideos ? Color.green : Color.secondary)
                        }
                    }

                    if state.stripIMessageImages || state.stripIMessageVideos {
                        Divider()
                        Toggle(isOn: $state.preserveIMessageStickers) {
                            VStack(alignment: .leading, spacing: 1) {
                                Text("Preserve all stickers (\(im.stickerCount) stickers, \(Formatters.bytes(im.stickerBytes)))")
                                    .font(.caption.bold())
                                Text("Protects Memoji, custom stickers, sticker packs, placed stickers, and StickerCache.")
                                    .font(.caption2)
                                    .foregroundStyle(.secondary)
                            }
                        }

                        Toggle(isOn: $state.deleteEmptyMediaMessages) {
                            VStack(alignment: .leading, spacing: 1) {
                                Text("Delete empty image-only message bubbles")
                                    .font(.caption.bold())
                                Text("Removes pure photo-only bubbles cleanly from sms.db so chats stay spotless; messages that also contain text keep their text.")
                                    .font(.caption2)
                                    .foregroundStyle(.secondary)
                            }
                        }
                    }
                } else {
                    Text("No sms.db attachment stats available in this backup.")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
            }
            .padding(6)
        }
    }
}

// MARK: - Step 3: Build & Verify Pruned Backup

private struct BuildAndVerifyView: View {
    @EnvironmentObject var state: AppState

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                HeaderBlock(
                    title: "Build & Verify Pruned Backup",
                    subtitle: "Uses macOS APFS copy-on-write cloning (nearly instant, ~0 extra disk space) and re-encrypts Manifest.db with your original BackupKeyBag."
                )

                GroupBox {
                    VStack(alignment: .leading, spacing: 12) {
                        HStack {
                            VStack(alignment: .leading, spacing: 2) {
                                Text("Source Backup (Untouched)")
                                    .font(.caption.bold())
                                Text(state.selectedBackupPath.isEmpty ? "None selected" : state.selectedBackupPath)
                                    .font(.caption.monospaced())
                                    .foregroundStyle(.secondary)
                                    .lineLimit(1)
                                    .truncationMode(.middle)
                            }
                            Spacer()
                        }

                        Divider()

                        HStack {
                            VStack(alignment: .leading, spacing: 2) {
                                Text("Pruned Output Directory")
                                    .font(.caption.bold())
                                TextField("Output path", text: $state.prunedOutputDir)
                                    .textFieldStyle(.roundedBorder)
                                    .font(.caption.monospaced())
                            }
                            Button("Browse…") {
                                if let picked = state.chooseFolder(title: "Choose Parent Folder for Pruned Backup") {
                                    let udid = URL(fileURLWithPath: state.selectedBackupPath).lastPathComponent
                                    state.prunedOutputDir = URL(fileURLWithPath: picked)
                                        .appendingPathComponent(udid.isEmpty ? "pruned-backup" : udid).path
                                }
                            }
                        }

                        HStack {
                            if state.operationMode == .inPlaceShrink {
                                Text("Mode: In-Place No-Wipe Shrink (0-byte image/video overwrites + cleaned sms.db)")
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            } else {
                                Text("Selected slices: \(state.selectedSliceIDs.sorted().joined(separator: ", "))")
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                            Spacer()
                            Button {
                                Task { await state.buildPrunedBackup() }
                            } label: {
                                Label(
                                    state.operationMode == .inPlaceShrink
                                        ? "Build & Verify In-Place Shrink Backup"
                                        : "Build & Verify Pruned Backup",
                                    systemImage: "scissors"
                                )
                            }
                            .buttonStyle(.borderedProminent)
                            .disabled(
                                state.isBusy
                                    || state.selectedBackupPath.isEmpty
                                    || (state.operationMode == .inPlaceShrink
                                        ? (!state.stripIMessageImages && !state.stripIMessageVideos)
                                        : (state.selectedSliceIDs.isEmpty && state.selectedAppBundleIDs.isEmpty))
                            )
                        }
                    }
                    .padding(6)
                }

                if let res = state.pruneResult {
                    GroupBox {
                        VStack(alignment: .leading, spacing: 12) {
                            HStack {
                                Image(systemName: res.verification.passed ? "checkmark.seal.fill" : "xmark.octagon.fill")
                                    .font(.title2)
                                    .foregroundStyle(res.verification.passed ? .green : .red)
                                VStack(alignment: .leading, spacing: 2) {
                                    Text(res.verification.passed ? "Integrity Verification Passed" : "Verification Failed")
                                        .font(.headline)
                                    Text(
                                        res.mode == "in_place_shrink"
                                            ? "In-Place No-Wipe Patch • \(res.zeroedBlobs ?? 0) files shrunk to 0 bytes • Reclaims \(Formatters.bytes(res.droppedBytes)) on iPhone • Stream size: \(Formatters.bytes(res.keptBytes))"
                                            : "Kept \(res.keptFiles) files (\(Formatters.bytes(res.keptBytes))) • Reclaimed \(Formatters.bytes(res.droppedBytes)) • APFS Cloned: \(res.clonedBlobs)"
                                    )
                                        .font(.caption)
                                        .foregroundStyle(.secondary)
                                }
                                Spacer()
                            }

                            Divider()

                            ForEach(res.verification.checks) { check in
                                HStack(spacing: 8) {
                                    Image(systemName: check.passed ? "checkmark.circle.fill" : "xmark.circle.fill")
                                        .foregroundStyle(check.passed ? .green : .red)
                                    Text(check.name)
                                        .font(.subheadline.bold())
                                    Spacer()
                                    Text(check.detail)
                                        .font(.caption)
                                        .foregroundStyle(.secondary)
                                }
                            }

                            if let msgClean = res.messageCleanSummary {
                                Divider()
                                HStack(alignment: .top, spacing: 8) {
                                    Image(systemName: "sparkles")
                                        .foregroundStyle(Color.accentColor)
                                    VStack(alignment: .leading, spacing: 2) {
                                        Text("iMessage Media Cleaned (sms.db Re-Encrypted & Verified)")
                                            .font(.subheadline.bold())
                                        Text("Deleted \(msgClean.deletedImages) image(s), \(msgClean.deletedVideos) video(s), and \(msgClean.deletedEmptyMessages) empty photo bubble(s) • Preserved \(msgClean.preservedStickers) sticker(s) and \(msgClean.updatedMixedMessages) text+photo message(s) • Saved \(Formatters.bytes(msgClean.reclaimedBytes))")
                                            .font(.caption)
                                            .foregroundStyle(.secondary)
                                    }
                                }
                            }

                            if !res.warnings.isEmpty {
                                Divider()
                                ForEach(res.warnings, id: \.self) { warning in
                                    Label(warning, systemImage: "exclamationmark.triangle.fill")
                                        .font(.caption)
                                        .foregroundStyle(.orange)
                                }
                            }
                        }
                        .padding(6)
                    }

                    HStack {
                        Button("← Adjust Slices") { state.currentStep = .inspectAndSelect }
                        Spacer()
                        Button {
                            state.currentStep = .wipeAndRestore
                        } label: {
                            Label("Proceed to Wipe & Restore →", systemImage: "arrow.clockwise.icloud")
                        }
                        .buttonStyle(.borderedProminent)
                        .disabled(!res.verification.passed)
                    }
                }
            }
            .padding(24)
        }
    }
}

// MARK: - Step 4: Wipe & Restore

private struct WipeAndRestoreView: View {
    @EnvironmentObject var state: AppState

    var canRestore: Bool {
        let checklistOK = state.isNoWipeRestore
            ? (state.confirmedBackupSafe && state.confirmedFindMyOff)
            : (state.confirmedBackupSafe && state.confirmedPhoneErased && state.confirmedFindMyOff)
        return !state.isBusy
            && state.selectedDevice != nil
            && state.pruneResult?.verification.passed == true
            && checklistOK
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                HeaderBlock(
                    title: state.isInPlaceResult
                        ? "Apply In-Place iMessage Shrink (No Wipe)"
                        : (state.isNoWipeRestore
                            ? "Restore Selected Slices (No Wipe)"
                            : "Erase iPhone & Restore Selected Data"),
                    subtitle: state.isInPlaceResult
                        ? "No factory erase needed. Streams only your cleaned sms.db + 0-byte image overwrites (plus Home Screen layout & settings if enabled) and protects your Camera Roll."
                        : (state.isNoWipeRestore
                            ? "No factory erase needed. Restores all checked core slices in one unified pass while leaving your installed third-party apps untouched."
                            : "Follow the pre-flight checklist on your iPhone 16 Pro, then stream your verified pruned backup directly over USB.")
                )

                // Pre-Flight Checklist
                GroupBox {
                    VStack(alignment: .leading, spacing: 12) {
                        Label("Pre-Flight Safety Checklist", systemImage: "checklist")
                            .font(.headline)

                        Toggle(isOn: $state.confirmedBackupSafe) {
                            VStack(alignment: .leading, spacing: 2) {
                                Text("1. My original full backup is safe and untouched")
                                    .font(.subheadline.bold())
                                Text(state.selectedBackupPath)
                                    .font(.caption2.monospaced())
                                    .foregroundStyle(.secondary)
                            }
                        }

                        if !state.isNoWipeRestore {
                            Toggle(isOn: $state.confirmedPhoneErased) {
                                VStack(alignment: .leading, spacing: 2) {
                                    Text("2. I erased my iPhone (Settings → General → Transfer or Reset → Erase All Content and Settings) and completed quick setup without restoring a backup")
                                        .font(.subheadline.bold())
                                    Text("Skip iCloud restore during Hello setup, land on the fresh Home Screen, plug in USB-C, and tap Trust.")
                                        .font(.caption)
                                        .foregroundStyle(.secondary)
                                }
                            }
                        }

                        Toggle(isOn: $state.confirmedFindMyOff) {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(
                                    state.isNoWipeRestore
                                        ? "2. Find My iPhone is temporarily turned OFF (Settings → [Your Name] → Find My → Find My iPhone)"
                                        : "3. Find My iPhone is temporarily turned OFF (or I haven't signed into Apple Account yet)"
                                )
                                    .font(.subheadline.bold())
                                Text("MobileBackup2 refuses restores while Find My iPhone is active. Turn Find My right back on immediately after reboot.")
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                        }
                    }
                    .padding(6)
                }

                // Target Device & Restore Button
                GroupBox {
                    VStack(alignment: .leading, spacing: 12) {
                        HStack {
                            Label("Target iPhone", systemImage: "iphone.gen3")
                                .font(.headline)
                            Spacer()
                            Button {
                                Task { await state.refreshDevices() }
                            } label: {
                                Label("Refresh USB", systemImage: "arrow.clockwise")
                            }
                            .disabled(state.isBusy)
                        }

                        if let dev = state.selectedDevice {
                            DeviceRowCard(device: dev, isSelected: true)
                        } else {
                            Text("Plug in your freshly erased iPhone via USB-C, unlock it, tap Trust, and click Refresh USB.")
                                .font(.caption)
                                .foregroundStyle(.orange)
                        }

                        DisclosureGroup("Advanced MobileBackup2 Flags (Safe Defaults Pre-Configured)", isExpanded: $state.showAdvancedRestoreFlags) {
                            VStack(alignment: .leading, spacing: 8) {
                                Picker("RestoreSystemFiles (Keychain & Wi-Fi):", selection: $state.restoreSystemFiles) {
                                    Text("Auto (Enabled when encrypted / Keychain or Wi-Fi included)").tag("auto")
                                    Text("Force Enabled (--system true)").tag("true")
                                    Text("Force Disabled (--system false)").tag("false")
                                }
                                Toggle("RestorePreserveSettings (keep fresh OS defaults for unbacked settings)", isOn: $state.restorePreserveSettings)
                                Toggle("RemoveItemsNotRestored (leave OFF for partial restore)", isOn: $state.restoreRemoveMissing)
                                Toggle("Copy backup before restore (leave OFF to save disk space)", isOn: $state.restoreCopyBackup)
                                Toggle("Reboot iPhone automatically after restore", isOn: $state.restoreReboot)
                            }
                            .font(.caption)
                            .padding(.top, 6)
                        }

                        Divider()

                        HStack {
                            if let res = state.pruneResult {
                                Text("Ready to stream \(Formatters.bytes(res.keptBytes)) (\(res.keptFiles) files)")
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            } else {
                                Text("Build a pruned backup in Step 3 first.")
                                    .font(.caption)
                                    .foregroundStyle(.orange)
                            }
                            Spacer()
                            Button {
                                Task { await state.startRestore() }
                            } label: {
                                Label(
                                    state.isInPlaceResult
                                        ? "Apply In-Place iMessage Shrink (No Wipe)"
                                        : (state.isNoWipeRestore
                                            ? "Restore Selected Slices (No Wipe)"
                                            : "Restore Pruned Backup to iPhone"),
                                    systemImage: "arrow.down.to.line.compact"
                                )
                            }
                            .buttonStyle(.borderedProminent)
                            .disabled(!canRestore)
                        }
                    }
                    .padding(6)
                }

                // Important Post-Reboot Partial Setup Guidance
                GroupBox {
                    HStack(alignment: .top, spacing: 12) {
                        Image(systemName: state.restoreCompleted ? "checkmark.circle.fill" : "info.circle.fill")
                            .font(.title2)
                            .foregroundStyle(state.restoreCompleted ? .green : .blue)
                        VStack(alignment: .leading, spacing: 6) {
                            Text(state.restoreCompleted ? "Restore Stream Complete — Important Next Step on iPhone!" : "What to Expect After the iPhone Reboots (iOS 17.2–27)")
                                .font(.headline)
                            Text("Because this is a selective partial restore, iOS may display a screen titled **Partial Setup** after rebooting with a large blue button (*Erase and Start Over*) and a smaller link underneath (**Continue with Partial Setup**).")
                                .font(.subheadline)
                            Text("Tap **Continue with Partial Setup** — do NOT tap Erase and Start Over. Then sign into iCloud to sync your Notes and re-enable Find My iPhone.")
                                .font(.subheadline.bold())
                        }
                    }
                    .padding(6)
                }
            }
            .padding(24)
        }
    }
}

// MARK: - Sheets & Chrome

private struct EncryptionPasswordSheet: View {
    @EnvironmentObject var state: AppState
    @State private var oldPassword = ""
    @State private var newPassword = ""
    @State private var confirmPassword = ""
    @State private var localError: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("Enable Encrypted Local Backups")
                .font(.headline)
            Text("Apple requires encrypted local backups to include Keychain, Apple Passwords, Wi-Fi passwords, and Health data. Your iPhone will prompt for its screen passcode to confirm.")
                .font(.caption)
                .foregroundStyle(.secondary)

            if state.selectedDevice?.willEncrypt == true {
                SecureField("Current Backup Password", text: $oldPassword)
            }
            SecureField("New Backup Password", text: $newPassword)
            SecureField("Confirm Backup Password", text: $confirmPassword)

            if let err = localError {
                Text(err).font(.caption).foregroundStyle(.red)
            }

            HStack {
                Button("Cancel") { state.showEncryptionSheet = false }
                Spacer()
                Button("Apply on iPhone") {
                    guard !newPassword.isEmpty else {
                        localError = "Enter a non-empty password."
                        return
                    }
                    guard newPassword == confirmPassword else {
                        localError = "Passwords do not match."
                        return
                    }
                    localError = nil
                    Task { await state.enableEncryption(newPassword: newPassword, oldPassword: oldPassword) }
                }
                .buttonStyle(.borderedProminent)
                .disabled(state.isBusy)
            }
        }
        .padding(20)
        .frame(width: 420)
    }
}

private struct UnlockBackupPasswordSheet: View {
    @EnvironmentObject var state: AppState
    @State private var enteredPassword = ""

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Label("Encrypted Backup Password", systemImage: "lock.fill")
                .font(.headline)
            Text("Enter the local backup password to unlock BackupKeyBag and inspect Manifest.db. The password stays in memory only and is never written to disk.")
                .font(.caption)
                .foregroundStyle(.secondary)

            SecureField("Backup Password", text: $enteredPassword)
                .onSubmit { submit() }

            if let err = state.passwordPromptError {
                Text(err).font(.caption).foregroundStyle(.red)
            }

            HStack {
                Button("Cancel") { state.showPasswordPromptSheet = false }
                Spacer()
                Button("Unlock & Analyze") { submit() }
                    .buttonStyle(.borderedProminent)
                    .disabled(enteredPassword.isEmpty || state.isBusy)
            }
        }
        .padding(20)
        .frame(width: 400)
        .onAppear {
            enteredPassword = state.backupPassword
        }
    }

    private func submit() {
        state.backupPassword = enteredPassword
        Task { await state.analyzeSelectedBackup() }
    }
}

private struct HeaderBlock: View {
    let title: String
    let subtitle: String

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(title)
                .font(.title2.bold())
            Text(subtitle)
                .font(.subheadline)
                .foregroundStyle(.secondary)
        }
    }
}

private struct ErrorBannerView: View {
    let message: String
    let dismiss: () -> Void

    var body: some View {
        HStack(spacing: 10) {
            Image(systemName: "exclamationmark.octagon.fill")
                .foregroundStyle(.red)
            Text(message)
                .font(.caption)
                .textSelection(.enabled)
            Spacer()
            Button("Dismiss", action: dismiss)
                .controlSize(.small)
        }
        .padding(10)
        .background(Color.red.opacity(0.12))
    }
}

private struct BottomStatusBar: View {
    @EnvironmentObject var state: AppState

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 12) {
                if state.isBusy {
                    ProgressView(value: state.progressPercent > 0 ? state.progressPercent : nil, total: 100)
                        .frame(width: 140)
                    Text("\(state.busyTitle): \(state.statusMessage)")
                        .font(.caption)
                        .lineLimit(1)
                        .truncationMode(.middle)
                    Spacer()
                    Button("Cancel") { state.cancelActiveOperation() }
                        .controlSize(.small)
                } else {
                    Circle().fill(Color.green).frame(width: 7, height: 7)
                    Text(state.statusMessage)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                    Spacer()
                }

                Button {
                    state.showLogs.toggle()
                } label: {
                    Label("Logs (\(state.logs.count))", systemImage: state.showLogs ? "chevron.down" : "chevron.up")
                }
                .buttonStyle(.borderless)
                .font(.caption)
            }
            .padding(.horizontal, 14)
            .padding(.vertical, 8)

            if state.showLogs {
                Divider()
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 3) {
                        ForEach(state.logs.reversed()) { entry in
                            HStack(alignment: .top, spacing: 8) {
                                Text(entry.timestamp, style: .time)
                                    .font(.caption2.monospaced())
                                    .foregroundStyle(.secondary)
                                Text(entry.message)
                                    .font(.caption2.monospaced())
                                    .foregroundStyle(color(for: entry.level))
                                    .textSelection(.enabled)
                            }
                        }
                    }
                    .padding(10)
                }
                .frame(height: 140)
                .background(Color(nsColor: .textBackgroundColor))
            }
        }
    }

    private func color(for level: LogEntry.Level) -> Color {
        switch level {
        case .info: return .primary
        case .success: return .green
        case .warning: return .orange
        case .error: return .red
        }
    }
}
