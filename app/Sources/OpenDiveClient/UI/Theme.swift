import AppKit
import SwiftUI

/// OpenDive design tokens. Every colour, font,
/// radius, spring and timing used by the overlay and the app comes from here.
public enum Theme {
    /// Light/dark colour from two hex values (alpha optional).
    static func dynamic(_ light: UInt32, _ dark: UInt32, la: CGFloat = 1, da: CGFloat = 1) -> Color {
        Color(nsColor: NSColor(name: nil) { app in
            let isDark = app.bestMatch(from: [.darkAqua, .vibrantDark, .accessibilityHighContrastDarkAqua]) != nil
            return isDark ? NSColor(hex: dark, alpha: da) : NSColor(hex: light, alpha: la)
        })
    }

    public enum Palette {
        /// The user's voice, and the one bright colour. Always with black, never text on white.
        public static let voice = Color(nsColor: NSColor(hex: 0xFFDD00))
        /// The box captions sit on.
        public static let caption = Color.black
        /// The accent for controls and marks on ordinary surfaces: black by day, yellow at night.
        public static let canopy = dynamic(0x111111, 0xFFDD00)
        /// Text and symbols on `canopy`.
        public static let onCanopy = dynamic(0xFFFFFF, 0x111111)
        public static let canopyHi = dynamic(0x4A4A4A, 0xFFEA70)
        public static let canopyDeep = dynamic(0x000000, 0xE0C200)
        public static let canopySoft = dynamic(0xFFDD00, 0xFFDD00, la: 0.55, da: 0.22)
        public static let sky = dynamic(0x00738A, 0x56D6EA)
        public static let hold = dynamic(0xE8590C, 0xFF8A3D)
        public static let cutaway = dynamic(0xD11A3A, 0xFF6076)
        public static let landed = dynamic(0x14803F, 0x45D07C)
        public static let ink = dynamic(0x111111, 0xF5F5F5)
        public static let ink2 = dynamic(0x555555, 0xB4B4B4)
        public static let ink3 = dynamic(0x7A7A7A, 0x8A8A8A)
        public static let hairline = dynamic(0x000000, 0xFFFFFF, la: 0.10, da: 0.10)
        public static let hairlineStrong = dynamic(0x000000, 0xFFFFFF, la: 0.20, da: 0.20)
        public static let surface = dynamic(0xFFFFFF, 0x1E1E1E)
        public static let surfaceSunken = dynamic(0xF0F0F0, 0x2A2A2A)
        public static let materialTint = dynamic(0xFFFFFF, 0x1E1E1E, la: 1, da: 1)
        public static let stratos = Color.black
    }

    public enum Typography {
        public static let display = Font.system(size: 26, weight: .semibold)
        public static let title = Font.system(size: 15, weight: .semibold)
        public static let headline = Font.system(size: 13, weight: .semibold)
        public static let body = Font.system(size: 13)
        public static let bubble = Font.system(size: 13.5, weight: .medium)
        public static let label = Font.system(size: 12, weight: .semibold)
        public static let callout = Font.system(size: 12)
        public static let caption = Font.system(size: 11, weight: .medium)
        /// Times and counts: digits that keep their width, in the same face as the rest.
        public static let figure = Font.system(size: 11, weight: .medium).monospacedDigit()
        /// Captions and titles: a wide, firm cut, like a voice that carries.
        public static func captionFont(_ size: CGFloat) -> NSFont { .systemFont(ofSize: size, weight: .semibold, width: .expanded) }
        public static let mono = Font.system(size: 11, design: .monospaced)
        public static let monoStrong = Font.system(size: 11, weight: .semibold, design: .monospaced)
    }

    public enum Radius {
        // Captions have square corners; things you press are barely rounded.
        public static let bubble: CGFloat = 6, popover: CGFloat = 10, window: CGFloat = 10, card: CGFloat = 6
        public static let field: CGFloat = 5, button: CGFloat = 5, segment: CGFloat = 4, keycap: CGFloat = 4
    }

    public enum Space {
        public static let s4: CGFloat = 4, s6: CGFloat = 6, s8: CGFloat = 8, s12: CGFloat = 12
        public static let s16: CGFloat = 16, s20: CGFloat = 20, s24: CGFloat = 24, s32: CGFloat = 32
        public static let popoverPadding: CGFloat = 14
    }

    public enum Motion {
        public static var reduce: Bool { NSWorkspace.shared.accessibilityDisplayShouldReduceMotion }
        static func spring(_ r: Double, _ d: Double) -> Animation {
            reduce ? .easeOut(duration: 0.2) : .spring(response: r, dampingFraction: d)
        }
        public static var snappy: Animation { spring(0.28, 0.82) }
        public static var buddy: Animation { spring(0.42, 0.72) }
        public static var soft: Animation { spring(0.55, 0.90) }
        public static var pop: Animation { spring(0.32, 0.60) }
    }

    public enum Duration {
        public static let micro = 0.12, fast = 0.18, base = 0.24, slow = 0.40
    }

    public enum Buddy {
        public static let size: CGFloat = 28
        public static let tip = CGPoint(x: 3, y: 3)
        public static let tipToCenter = CGSize(width: 13, height: 13)
        public static let restOffset = CGSize(width: 24, height: 20)
        public static let breathPeriod: Double = 3.6
        public static func flightDuration(_ d: CGFloat) -> Double { min(max(Double(d) / 900, 0.55), 1.2) / speed.factor }

        /// How fast the companion glides to a target (Settings > Drawings).
        public enum Speed: String, CaseIterable, Sendable {
            case slow, normal, fast
            public var factor: Double { self == .slow ? 0.65 : self == .fast ? 1.6 : 1 }
        }
        nonisolated(unsafe) public static var speed: Speed = .normal
        public static func arcLift(_ d: CGFloat) -> CGFloat { min(d * 0.22, 110) }
        public static let trailSamples = 12
        public static let trailStep: Double = 0.022
        public static let maxTilt: Double = 40
        public static let pillGap: CGFloat = 22
    }

    public enum Accessibility {
        public static var increaseContrast: Bool { NSWorkspace.shared.accessibilityDisplayShouldIncreaseContrast }
        public static var reduceTransparency: Bool { NSWorkspace.shared.accessibilityDisplayShouldReduceTransparency }
    }
}

/// What the pointer shows. One mapping from protocol labels, in one place.
public enum BuddyState: String, CaseIterable, Sendable {
    case idle, listening, thinking, working, waiting, paused, error, done

    public init(label: String) {
        switch label {
        case "Listening": self = .listening
        case "Thinking": self = .thinking
        case "Working": self = .working
        case "Paused": self = .paused
        case "Waiting for you": self = .waiting
        default: self = .idle
        }
    }

    public var word: String {
        switch self {
        case .idle: return ""
        case .listening: return "Listening"
        case .thinking: return "Thinking"
        case .working: return "Working"
        case .waiting: return "Waiting for you"
        case .paused: return "Paused"
        case .error: return "Error"
        case .done: return "Done"
        }
    }

    public var dot: Color {
        switch self {
        case .waiting, .paused: return Theme.Palette.hold
        case .error: return Theme.Palette.cutaway
        case .done: return Theme.Palette.landed
        default: return Theme.Palette.canopy
        }
    }

    /// The pointer's body. It is black while OpenDive listens and thinks and
    /// turns yellow when it acts, so "it is doing something" reads at a glance.
    public var fill: Color {
        switch self {
        case .working: return Theme.Palette.voice
        case .waiting, .paused: return Color(nsColor: NSColor(hex: 0xE8590C))
        case .error: return Color(nsColor: NSColor(hex: 0xD11A3A))
        case .done: return Color(nsColor: NSColor(hex: 0x14803F))
        default: return Theme.Palette.caption
        }
    }
}

extension NSColor {
    convenience init(hex: UInt32, alpha: CGFloat = 1) {
        self.init(srgbRed: CGFloat((hex >> 16) & 0xFF) / 255, green: CGFloat((hex >> 8) & 0xFF) / 255,
                  blue: CGFloat(hex & 0xFF) / 255, alpha: alpha)
    }
}

/// Material that honours Reduce Transparency and Increase Contrast.
public struct FloatingSurface<S: Shape>: ViewModifier {
    let shape: S
    let material: Material
    public func body(content: Content) -> some View {
        let solid = Theme.Accessibility.reduceTransparency || Theme.Accessibility.increaseContrast
            || ProcessInfo.processInfo.environment["OPENDIVE_SOLID"] == "1"
        content
            .background {
                if solid {
                    shape.fill(Theme.Palette.surface)
                } else {
                    shape.fill(material).overlay(shape.fill(Theme.Palette.materialTint))
                }
            }
            .overlay(shape.stroke(Theme.Accessibility.increaseContrast ? Theme.Palette.ink.opacity(0.35) : Theme.Palette.hairline,
                                  lineWidth: Theme.Accessibility.increaseContrast ? 1 : 0.5))
            .shadow(color: .black.opacity(0.16), radius: 9, y: 6)
            .shadow(color: .black.opacity(0.10), radius: 1, y: 1)
    }
}

extension View {
    public func floatingSurface<S: Shape>(_ shape: S, material: Material = .ultraThinMaterial) -> some View {
        modifier(FloatingSurface(shape: shape, material: material))
    }
}
