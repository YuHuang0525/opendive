import Foundation
import Testing
@testable import OpenDiveApp

@Test func localFileOnlyReadsSelectedProviderAssignments() {
    let values = AppKeys.parse("""
        # A comment
        DEEPGRAM_API_KEY = "mock-deepgram=="
        ANTHROPIC_API_KEY='mock-anthropic'
        OPENAI_API_KEY=unselected
        PATH=/untrusted
        OPENDIVE_OWNER_TOKEN=no
        """, accounts: ["DEEPGRAM_API_KEY", "ANTHROPIC_API_KEY", "PATH", "OPENDIVE_OWNER_TOKEN"])
    #expect(values == ["DEEPGRAM_API_KEY": "mock-deepgram==", "ANTHROPIC_API_KEY": "mock-anthropic"])
    #expect(AppKeys.parse("DEEPGRAM_API_KEY=a\nDEEPGRAM_API_KEY=\n", accounts: ["DEEPGRAM_API_KEY"]).isEmpty)
}

@Test func localFileModeRequiresAPrivateRegularFileAndReloadsEdits() throws {
    let fm = FileManager.default
    let folder = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    try fm.createDirectory(at: folder, withIntermediateDirectories: true)
    defer { try? fm.removeItem(at: folder) }
    let file = folder.appendingPathComponent(".env")
    let keys = AppKeys(file: file)
    let account = "DEEPGRAM_API_KEY"
    #expect(!keys.has(account: account))
    try "DEEPGRAM_API_KEY=first\n".write(to: file, atomically: true, encoding: .utf8)
    try fm.setAttributes([.posixPermissions: 0o600], ofItemAtPath: file.path)
    #expect(keys.read(account: account) == "first")
    try "DEEPGRAM_API_KEY=second\n".write(to: file, atomically: false, encoding: .utf8)
    #expect(keys.read(account: account) == "second")
    let link = folder.appendingPathComponent("link")
    try fm.createSymbolicLink(at: link, withDestinationURL: file)
    #expect(!AppKeys(file: link).has(account: account))
    try fm.setAttributes([.posixPermissions: 0o644], ofItemAtPath: file.path)
    #expect(!keys.has(account: account))
}
