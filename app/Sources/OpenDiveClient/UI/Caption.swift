import AppKit
import SwiftUI

// OpenDive's look is captions: what is said lands on the screen as subtitles.
// As in subtitles, colour says who is speaking: the user is yellow, OpenDive is
// white, both on black. Nothing else in the app uses that pairing.

/// Who is speaking.
public enum CaptionRole: Sendable {
    case you, app
    var color: Color { self == .you ? Theme.Palette.voice : .white }
}

/// Text set like a subtitle: every line sits on its own tight black box.
public struct Caption: View {
    let text: String
    let role: CaptionRole
    let font: NSFont
    let maxWidth: CGFloat
    let inset: CGSize
    /// Boxes disappear on a black background, where only the text is needed.
    var boxed = true
    var limit: Int?

    public init(_ text: String, role: CaptionRole, font: NSFont = Theme.Typography.captionFont(13.5), maxWidth: CGFloat,
                inset: CGSize = CGSize(width: 8, height: 4), boxed: Bool = true, limit: Int? = nil) {
        self.text = text
        self.role = role
        self.font = font
        self.maxWidth = maxWidth
        self.inset = inset
        self.boxed = boxed
        self.limit = limit
    }

    public var body: some View {
        let lines = Self.lines(text, font: font, width: maxWidth - (boxed ? 2 * inset.width : 0), limit: limit)
        VStack(alignment: .leading, spacing: 0) {
            ForEach(lines.indices, id: \.self) { i in
                Text(lines[i]).font(Font(font)).foregroundStyle(role.color).lineLimit(1).fixedSize()
                    .padding(.horizontal, boxed ? inset.width : 0)
                    .padding(.vertical, boxed ? inset.height : 1)
                    .background { if boxed { Rectangle().fill(Theme.Palette.caption) } }
            }
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(text)
    }

    /// Greedy line breaks, measured with the font that draws them. A word wider
    /// than the line is broken between characters, so nothing is ever cut off.
    public static func lines(_ text: String, font: NSFont, width: CGFloat, limit: Int? = nil) -> [String] {
        func wide(_ s: String) -> CGFloat { ceil((s as NSString).size(withAttributes: [.font: font]).width) }
        var out: [String] = []
        for paragraph in text.split(separator: "\n", omittingEmptySubsequences: true) {
            var line = ""
            for word in paragraph.split(separator: " ", omittingEmptySubsequences: true).map(String.init) {
                let joined = line.isEmpty ? word : line + " " + word
                if wide(joined) <= width { line = joined; continue }
                if !line.isEmpty { out.append(line) }
                line = ""
                for ch in word {
                    if !line.isEmpty, wide(line + String(ch)) > width { out.append(line); line = "" }
                    line.append(ch)
                }
            }
            if !line.isEmpty { out.append(line) }
        }
        if let limit, out.count > limit, limit > 0 {
            out = Array(out.prefix(limit))
            var last = out[limit - 1]
            while !last.isEmpty, wide(last + "\u{2026}") > width { last.removeLast() }
            out[limit - 1] = last.trimmingCharacters(in: .whitespaces) + "\u{2026}"
        }
        return out
    }
}

/// Three bars: still when idle, moved by the microphone while listening, a
/// slow wave while thinking. The same mark in the pointer, icon and popover.
public struct VoiceBars: View {
    public enum Motion: Sendable { case still, voice, wave }
    let motion: Motion
    let level: Double
    let time: Double
    let color: Color
    let bar: CGFloat
    let height: CGFloat

    public init(_ motion: Motion, level: Double = 0, time: Double = 0, color: Color, bar: CGFloat = 2.4, height: CGFloat = 10) {
        self.motion = motion
        self.level = level
        self.time = time
        self.color = color
        self.bar = bar
        self.height = height
    }

    public static func size(_ i: Int, _ motion: Motion, level: Double, time: Double, reduce: Bool) -> Double {
        let rest = [0.42, 0.9, 0.42][i]
        switch motion {
        case .still: return rest
        case .wave: return reduce ? rest : 0.36 + 0.52 * (0.5 + 0.5 * sin(time * 5 - Double(i) * 1.2))
        case .voice:
            let reach = [0.7, 1.0, 0.8][i] * min(1, max(0, level))
            return min(1, 0.26 + 0.74 * reach * (reduce ? 1 : 0.65 + 0.35 * sin(time * 11 + Double(i) * 2.1)))
        }
    }

    public var body: some View {
        HStack(spacing: bar * 0.85) {
            ForEach(0..<3, id: \.self) { i in
                RoundedRectangle(cornerRadius: bar / 2).fill(color)
                    .frame(width: bar, height: max(bar, height * Self.size(i, motion, level: level, time: time, reduce: Theme.Motion.reduce)))
            }
        }
        .frame(height: height)
        .accessibilityHidden(true)
    }
}
