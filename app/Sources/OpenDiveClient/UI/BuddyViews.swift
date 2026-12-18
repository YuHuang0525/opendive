import AppKit
import SwiftUI

/// The pointer: a caption box whose top-left corner is pulled out to a point.
/// In a 28 pt box the tip is at (3, 3), the hotspot; the box is centred on (17, 16).
public struct PointerShape: Shape {
    public init() {}
    public func path(in rect: CGRect) -> Path {
        let k = rect.width / 28
        func p(_ x: CGFloat, _ y: CGFloat) -> CGPoint { CGPoint(x: rect.minX + x * k, y: rect.minY + y * k) }
        var path = Path()
        path.move(to: p(3, 3))
        path.addLine(to: p(14.5, 7.4))
        path.addArc(tangent1End: p(27.2, 7.4), tangent2End: p(27.2, 24.6), radius: 3.6 * k)
        path.addArc(tangent1End: p(27.2, 24.6), tangent2End: p(7, 24.6), radius: 3.6 * k)
        path.addArc(tangent1End: p(7, 24.6), tangent2End: p(7, 14.5), radius: 3.6 * k)
        path.addLine(to: p(7, 14.5))
        path.closeSubpath()
        return path
    }
    static let center = CGPoint(x: 17.1, y: 16)
}

/// What is inside the pointer: the voice bars, or a sign for states that need one.
struct BuddyGlyph: View {
    let state: BuddyState
    var level: Double = 0
    var time: Double = 0
    var body: some View {
        Group {
            switch state {
            case .paused, .waiting:
                HStack(spacing: 2.6) {
                    RoundedRectangle(cornerRadius: 0.8).frame(width: 2.6, height: 8)
                    RoundedRectangle(cornerRadius: 0.8).frame(width: 2.6, height: 8)
                }
            case .error: Text("!").font(.system(size: 12, weight: .heavy))
            case .done: Image(systemName: "checkmark").font(.system(size: 9, weight: .heavy))
            case .listening: VoiceBars(.voice, level: level, time: time, color: Theme.Palette.voice, height: 12)
            case .thinking: VoiceBars(.wave, time: time, color: .white, height: 11)
            case .working: VoiceBars(.still, color: .black, height: 11)
            case .idle: VoiceBars(.still, color: Theme.Palette.voice, height: 10)
            }
        }
        .foregroundStyle(.white)
        .position(PointerShape.center)
        .transition(.opacity)
    }
}

/// The companion body with its state effects. 28 x 28, tip at (3, 3).
public struct BuddyView: View {
    public let state: BuddyState
    public var micLevel: Double = 0
    public var time: Double = 0
    public var breath: Double = 0
    public var burst: Double? = nil  // seconds since a done burst started

    public init(state: BuddyState, micLevel: Double = 0, time: Double = 0, breath: Double = 0, burst: Double? = nil) {
        self.state = state
        self.micLevel = micLevel
        self.time = time
        self.breath = breath
        self.burst = burst
    }

    public var body: some View {
        ZStack {
            if let b = burst, b < 0.6 {
                PointerShape().stroke(state.fill, lineWidth: 2)
                    .scaleEffect(1 + 0.7 * (b / 0.6), anchor: UnitPoint(x: 17.1 / 28, y: 16 / 28))
                    .opacity(0.6 * (1 - b / 0.6))
            }
            // White around black around the body: it stands out on any app, light or dark.
            PointerShape().stroke(.white, style: StrokeStyle(lineWidth: Theme.Accessibility.increaseContrast ? 5 : 3.6, lineJoin: .round))
            PointerShape().fill(state.fill)
            PointerShape().stroke(.black, style: StrokeStyle(lineWidth: 1.2, lineJoin: .round))
            BuddyGlyph(state: state, level: micLevel, time: time)
        }
        .frame(width: 28, height: 28)
        .compositingGroup()
        .shadow(color: .black.opacity(0.35), radius: 2.5, y: 1.5)
        .scaleEffect(1 + 0.02 * breath, anchor: UnitPoint(x: 17.1 / 28, y: 16 / 28))
        .animation(.easeInOut(duration: Theme.Duration.fast), value: state)
        .accessibilityHidden(true)
    }
}

/// The caption under the pointer: what OpenDive is doing, and a stop button.
public struct LabelPill: View {
    public let state: BuddyState
    public let text: String
    public var time: Double = 0
    public var onStop: () -> Void

    public init(state: BuddyState, text: String, time: Double = 0, onStop: @escaping () -> Void) {
        self.state = state
        self.text = text
        self.time = time
        self.onStop = onStop
    }

    public var body: some View {
        HStack(spacing: 8) {
            Text(text).font(Font(Theme.Typography.captionFont(12))).foregroundStyle(.white)
                .contentTransition(.interpolate)
            Button(action: onStop) {
                RoundedRectangle(cornerRadius: 1).fill(.black).frame(width: 7, height: 7)
                    .frame(width: 18, height: 18)
                    .background(RoundedRectangle(cornerRadius: 3).fill(.white))
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityLabel("Stop task")
        }
        .padding(.leading, 9)
        .padding(.trailing, 4)
        .frame(height: 26)
        .captionBox()
        .fixedSize()
        .accessibilityElement(children: .combine)
        .accessibilityLabel("OpenDive, \(text)")
    }
}

extension View {
    /// Black with a thin light edge, so it keeps its outline over a dark app.
    func captionBox() -> some View {
        background(Rectangle().fill(Theme.Palette.caption))
            .overlay(Rectangle().stroke(.white.opacity(Theme.Accessibility.increaseContrast ? 0.9 : 0.28), lineWidth: 1))
            .shadow(color: .black.opacity(0.25), radius: 5, y: 2)
    }
}

/// Countdown ring + summary + Cancel / Now. Replaces the label pill.
public struct ConfirmPill: View {
    public let summary: String
    public let remaining: Double
    public let total: Double
    public var hovering = false
    public var onApprove: (BuddyModel.ConfirmSource) -> Void
    public var onCancel: () -> Void

    public init(summary: String, remaining: Double, total: Double, hovering: Bool = false,
                onApprove: @escaping (BuddyModel.ConfirmSource) -> Void, onCancel: @escaping () -> Void)
    {
        self.summary = summary
        self.remaining = remaining
        self.total = total
        self.hovering = hovering
        self.onApprove = onApprove
        self.onCancel = onCancel
    }

    public var body: some View {
        let secs = Int(remaining.rounded(.up))
        HStack(spacing: 8) {
            ZStack {
                Circle().stroke(.white.opacity(hovering ? 0.15 : 0.28), lineWidth: 2.2)
                Circle().trim(from: 0, to: total > 0 ? remaining / total : 0)
                    .stroke(BuddyState.waiting.fill, style: StrokeStyle(lineWidth: 2.2, lineCap: .round))
                    .rotationEffect(.degrees(-90))
                Text("\(secs)").font(Theme.Typography.figure).foregroundStyle(.white)
            }
            .frame(width: 22, height: 22)
            Text(summary).font(Font(Theme.Typography.captionFont(12))).foregroundStyle(.white).lineLimit(1)
            Text("in \(secs) s").font(Theme.Typography.callout.monospacedDigit()).foregroundStyle(.white.opacity(0.75))
            Rectangle().fill(.white.opacity(0.3)).frame(width: 0.5, height: 18)
            Button("Cancel", action: onCancel)
                .buttonStyle(PillTextButton(filled: true))
                .keyboardShortcut(.cancelAction)
            // No Return shortcut: a Return still on its way from the agent's
            // own typed line must never approve. Esc still cancels.
            Button("Now") { onApprove(Self.buttonSource()) }
                .buttonStyle(PillTextButton(filled: false))
        }
        .padding(.leading, 6)
        .padding(.trailing, 6)
        .frame(height: 34)
        .captionBox()
        .fixedSize()
        .accessibilityElement(children: .contain)
        .accessibilityLabel("OpenDive wants to \(summary.lowercased()) in \(secs) seconds")
        .accessibilityAction(named: "Cancel", onCancel)
        .accessibilityAction(named: "Do it now") { onApprove(.accessibility) }
    }

    /// A click, or a key on the focused button (full keyboard access).
    static func buttonSource() -> BuddyModel.ConfirmSource {
        switch (NSApp as NSApplication?)?.currentEvent?.type {
        case .keyDown?, .keyUp?: return .key
        default: return .click
        }
    }
}

/// On a caption: the safe choice is a white block, the other is yellow text.
struct PillTextButton: ButtonStyle {
    let filled: Bool
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(Theme.Typography.label)
            .foregroundStyle(filled ? .black : Theme.Palette.voice)
            .padding(.horizontal, 10)
            .frame(height: 22)
            .background(RoundedRectangle(cornerRadius: 3).fill(.white.opacity(filled ? 1 : 0.14)))
            .opacity(configuration.isPressed ? 0.7 : 1)
            .contentShape(Rectangle())
    }
}

/// What was just said, next to the pointer: the user's words in yellow while
/// they speak, OpenDive's in white.
public struct SpeechBubble: View {
    public let bubble: BuddyModel.Bubble
    public let time: Double

    public var body: some View {
        let role: CaptionRole = bubble.style == .transcript ? .you : .app
        Caption(String(bubble.text.prefix(bubble.visible(at: time))), role: role, maxWidth: 240, limit: 4)
            .shadow(color: .black.opacity(0.25), radius: 5, y: 2)
            .opacity(bubble.opacity(at: time))
            .accessibilityHidden(true)
    }
}
