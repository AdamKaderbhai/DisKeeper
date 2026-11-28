// Engine.swift: runs the bundled Python engine (Resources/engine/engine.py).
// One process per command: JSON in on stdin, one JSON object out on stdout.
// All the safety rules (what may be scanned or moved) live in the engine;
// this app only shows results and passes along what the owner confirmed.

import Foundation

enum EngineError: LocalizedError {
    case missing(String)
    case failed(String)
    var errorDescription: String? {
        switch self {
        case .missing(let s), .failed(let s): return s
        }
    }
}

enum Engine {
    static let python = "/usr/bin/python3"

    /// Bundled engine, or DISKKEEPER_ENGINE=<folder> when running a dev build.
    static var directory: URL? {
        if let dev = ProcessInfo.processInfo.environment["DISKKEEPER_ENGINE"] {
            return URL(fileURLWithPath: dev)
        }
        guard let res = Bundle.main.resourceURL?.appendingPathComponent("engine") else { return nil }
        return FileManager.default.fileExists(atPath: res.appendingPathComponent("engine.py").path) ? res : nil
    }

    static func call<T: Decodable>(_ command: String, _ payload: [String: Any] = [:],
                                   as type: T.Type) async throws -> T {
        let data = try await run(command, payload)
        guard let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            throw EngineError.failed("The engine sent something unexpected.")
        }
        if obj["ok"] as? Bool != true {
            throw EngineError.failed(obj["error"] as? String ?? "Something went wrong.")
        }
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(T.self, from: data)
    }

    private static func run(_ command: String, _ payload: [String: Any]) async throws -> Data {
        guard let dir = directory else {
            throw EngineError.missing("Diskkeeper's engine is missing from the app. Rebuild it with `make build`.")
        }
        guard FileManager.default.isExecutableFile(atPath: python) else {
            throw EngineError.missing("Python 3 isn't installed. Run `xcode-select --install` in Terminal.")
        }
        let input = try JSONSerialization.data(withJSONObject: payload)

        return try await withCheckedThrowingContinuation { cont in
            DispatchQueue.global(qos: .userInitiated).async {
                let p = Process()
                p.executableURL = URL(fileURLWithPath: python)
                // -E ignore PYTHON* env vars, -s no user site-packages,
                // -B never write .pyc files into the app bundle.
                p.arguments = ["-E", "-s", "-B", dir.appendingPathComponent("engine.py").path, command]
                p.currentDirectoryURL = dir
                let stdin = Pipe(), stdout = Pipe(), stderr = Pipe()
                p.standardInput = stdin
                p.standardOutput = stdout
                p.standardError = stderr
                do { try p.run() } catch {
                    cont.resume(throwing: EngineError.failed("Couldn't start Python: \(error.localizedDescription)"))
                    return
                }
                // Drain stderr on its own queue so a chatty engine can't block.
                var errData = Data()
                let group = DispatchGroup()
                group.enter()
                DispatchQueue.global().async {
                    errData = stderr.fileHandleForReading.readDataToEndOfFile()
                    group.leave()
                }
                stdin.fileHandleForWriting.write(input)
                try? stdin.fileHandleForWriting.close()
                let out = stdout.fileHandleForReading.readDataToEndOfFile()
                p.waitUntilExit()
                group.wait()
                if out.isEmpty {
                    let msg = String(data: errData, encoding: .utf8)?
                        .split(separator: "\n").last.map(String.init) ?? "The engine stopped unexpectedly."
                    cont.resume(throwing: EngineError.failed(msg))
                } else {
                    cont.resume(returning: out)
                }
            }
        }
    }
}
