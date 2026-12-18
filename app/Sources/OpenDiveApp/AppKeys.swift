import Darwin
import Foundation
import OpenDiveClient
import OpenDiveCore

/// File mode is an explicit local preference. Even an unreadable or empty
/// file must never fall through to a Keychain query.
struct AppKeys {
    let file: URL?

    static let current: AppKeys = {
        let enabled = Bundle.main.bundleIdentifier == "app.opendive.mac"
            && UserDefaults.standard.bool(forKey: "localEnvKeys")
        let folder = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        return AppKeys(file: enabled ? folder.appendingPathComponent("OpenDive/.env") : nil)
    }()

    func keys(for accounts: [String]) -> [String: String] {
        guard let file else { return KeychainStore.keys(for: accounts) }
        let fd = open(file.path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK)
        guard fd >= 0 else { return [:] }
        let handle = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
        defer { try? handle.close() }
        var info = stat()
        guard fstat(fd, &info) == 0, info.st_mode & S_IFMT == S_IFREG,
              info.st_uid == geteuid(), info.st_mode & 0o077 == 0,
              let data = try? handle.read(upToCount: 65537), data.count <= 65536,
              let text = String(data: data, encoding: .utf8) else { return [:] }
        return Self.parse(text, accounts: accounts)
    }

    /// Only literal API key assignments. No shell evaluation, interpolation
    /// or changes to the app's own process environment.
    static func parse(_ text: String, accounts: [String]) -> [String: String] {
        let permitted = Set(accounts).intersection(BrainLaunch.keyAccounts)
        var keys: [String: String] = [:]
        for line in text.split(whereSeparator: { $0.isNewline }) {
            guard let split = line.firstIndex(of: "=") else { continue }
            let name = line[..<split].trimmingCharacters(in: .whitespaces)
            guard permitted.contains(name) else { continue }
            var value = line[line.index(after: split)...].trimmingCharacters(in: .whitespaces)
            if value.count >= 2, value.first == value.last, value.first == "\"" || value.first == "'" {
                value = String(value.dropFirst().dropLast())
            }
            keys[name] = value.isEmpty || value.contains(where: { $0.isWhitespace || $0.isNewline || $0 == "\0" }) ? nil : value
        }
        return keys
    }

    func read(account: String) -> String? {
        keys(for: [account])[account]
    }

    func has(account: String) -> Bool {
        file == nil ? KeychainStore.has(account: account) : read(account: account) != nil
    }
}
