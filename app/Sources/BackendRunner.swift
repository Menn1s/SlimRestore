import Foundation

struct BackendError: LocalizedError {
    let code: String
    let message: String

    var errorDescription: String? { message }
}

final class BackendRunner: @unchecked Sendable {
    let projectRoot: URL
    let pythonPath: URL
    let backendDir: URL

    private var activeProcess: Process?
    private let lock = NSLock()

    init() {
        let root = BackendRunner.resolveProjectRoot()
        self.projectRoot = root
        self.pythonPath = root.appendingPathComponent(".venv/bin/python")
        self.backendDir = root.appendingPathComponent("backend")
    }

    static func resolveProjectRoot() -> URL {
        // 1. Info.plist SlicerProjectRoot (injected by build_app.sh for .app bundle)
        if let configured = Bundle.main.object(forInfoDictionaryKey: "SlicerProjectRoot") as? String {
            let url = URL(fileURLWithPath: configured)
            if FileManager.default.fileExists(atPath: url.appendingPathComponent("backend/slicer/cli.py").path) {
                return url
            }
        }
        // 2. Environment variable override
        if let envRoot = ProcessInfo.processInfo.environment["SLICER_PROJECT_ROOT"] {
            let url = URL(fileURLWithPath: envRoot)
            if FileManager.default.fileExists(atPath: url.appendingPathComponent("backend/slicer/cli.py").path) {
                return url
            }
        }
        // 3. Walk up from executable path
        var cursor = Bundle.main.executableURL?.deletingLastPathComponent()
            ?? URL(fileURLWithPath: FileManager.default.currentDirectoryPath)
        for _ in 0..<8 {
            if FileManager.default.fileExists(atPath: cursor.appendingPathComponent("backend/slicer/cli.py").path) {
                return cursor
            }
            cursor.deleteLastPathComponent()
        }
        // 4. Default workspace location
        return URL(fileURLWithPath: NSHomeDirectory()).appendingPathComponent("Projects/iPhoneBackupSlicer")
    }

    func cancelActive() {
        lock.lock()
        let proc = activeProcess
        lock.unlock()
        if let proc = proc, proc.isRunning {
            proc.terminate()
        }
    }

    func run<T: Decodable>(
        args: [String],
        env: [String: String] = [:],
        onProgress: (@Sendable (Double, String) -> Void)? = nil
    ) async throws -> T {
        guard FileManager.default.isExecutableFile(atPath: pythonPath.path) else {
            throw BackendError(
                code: "missing_venv",
                message: "Python backend virtualenv not found at \(pythonPath.path)"
            )
        }

        return try await withCheckedThrowingContinuation { continuation in
            DispatchQueue.global(qos: .userInitiated).async {
                let process = Process()
                process.executableURL = self.pythonPath
                process.arguments = ["-u", "-m", "slicer"] + args
                process.currentDirectoryURL = self.backendDir

                var mergedEnv = ProcessInfo.processInfo.environment
                mergedEnv["PYTHONPATH"] = self.backendDir.path
                mergedEnv["PYTHONUNBUFFERED"] = "1"
                for (k, v) in env {
                    mergedEnv[k] = v
                }
                process.environment = mergedEnv

                let stdoutPipe = Pipe()
                let stderrPipe = Pipe()
                process.standardOutput = stdoutPipe
                process.standardError = stderrPipe

                var resultData: Data?
                var parsedError: BackendError?
                var stderrText = ""

                let stderrQueue = DispatchQueue(label: "slicer.stderr")
                stderrPipe.fileHandleForReading.readabilityHandler = { handle in
                    let chunk = handle.availableData
                    if !chunk.isEmpty, let str = String(data: chunk, encoding: .utf8) {
                        stderrQueue.async { stderrText += str }
                    }
                }

                var lineBuffer = Data()
                let handleLine: (Data) -> Void = { lineData in
                    guard !lineData.isEmpty else { return }
                    guard let obj = try? JSONSerialization.jsonObject(with: lineData) as? [String: Any],
                          let type = obj["type"] as? String
                    else {
                        return
                    }
                    switch type {
                    case "progress":
                        let pct = obj["percent"] as? Double ?? 0
                        let msg = obj["message"] as? String ?? ""
                        onProgress?(pct, msg)
                    case "result":
                        if let payload = obj["data"],
                           let encoded = try? JSONSerialization.data(withJSONObject: payload) {
                            resultData = encoded
                        }
                    case "error":
                        let code = obj["code"] as? String ?? "backend_error"
                        let msg = obj["message"] as? String ?? "Unknown backend error"
                        parsedError = BackendError(code: code, message: msg)
                    default:
                        break
                    }
                }

                stdoutPipe.fileHandleForReading.readabilityHandler = { handle in
                    let chunk = handle.availableData
                    if chunk.isEmpty { return }
                    lineBuffer.append(chunk)
                    while let nlIndex = lineBuffer.firstIndex(of: 0x0A) {
                        let line = lineBuffer.subdata(in: lineBuffer.startIndex..<nlIndex)
                        lineBuffer.removeSubrange(lineBuffer.startIndex...nlIndex)
                        handleLine(line)
                    }
                }

                self.lock.lock()
                self.activeProcess = process
                self.lock.unlock()

                do {
                    try process.run()
                    process.waitUntilExit()
                } catch {
                    self.lock.lock()
                    self.activeProcess = nil
                    self.lock.unlock()
                    continuation.resume(throwing: error)
                    return
                }

                stdoutPipe.fileHandleForReading.readabilityHandler = nil
                stderrPipe.fileHandleForReading.readabilityHandler = nil

                let remainingOut = stdoutPipe.fileHandleForReading.readDataToEndOfFile()
                if !remainingOut.isEmpty {
                    lineBuffer.append(remainingOut)
                }
                while let nlIndex = lineBuffer.firstIndex(of: 0x0A) {
                    let line = lineBuffer.subdata(in: lineBuffer.startIndex..<nlIndex)
                    lineBuffer.removeSubrange(lineBuffer.startIndex...nlIndex)
                    handleLine(line)
                }
                if !lineBuffer.isEmpty {
                    handleLine(lineBuffer)
                }

                let remainingErr = stderrPipe.fileHandleForReading.readDataToEndOfFile()
                if let tail = String(data: remainingErr, encoding: .utf8) {
                    stderrQueue.sync { stderrText += tail }
                }

                self.lock.lock()
                self.activeProcess = nil
                self.lock.unlock()

                if let err = parsedError {
                    continuation.resume(throwing: err)
                    return
                }

                if let data = resultData {
                    do {
                        let decoded = try JSONDecoder().decode(T.self, from: data)
                        continuation.resume(returning: decoded)
                    } catch {
                        continuation.resume(
                            throwing: BackendError(
                                code: "decode_error",
                                message: "Failed to decode backend response: \(error.localizedDescription)"
                            )
                        )
                    }
                    return
                }

                let msg = stderrText.trimmingCharacters(in: .whitespacesAndNewlines)
                continuation.resume(
                    throwing: BackendError(
                        code: "exit_\(process.terminationStatus)",
                        message: msg.isEmpty
                            ? "Backend exited with status \(process.terminationStatus)"
                            : msg
                    )
                )
            }
        }
    }
}
