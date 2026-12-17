#!/usr/bin/env swift
// Generate Sayfall's macOS AppIcon.icns: a speech bubble that points at where it clicks.
// Usage: swift app/scripts/make_icon.swift [output.icns]
import AppKit
import CoreGraphics
import Foundation

let outPath = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : "app/Resources/AppIcon.icns"

func color(_ hex: UInt32, alpha: CGFloat = 1.0) -> CGColor {
    CGColor(
        colorSpace: CGColorSpace(name: CGColorSpace.sRGB)!,
        components: [
            CGFloat((hex >> 16) & 0xFF) / 255.0,
            CGFloat((hex >> 8) & 0xFF) / 255.0,
            CGFloat(hex & 0xFF) / 255.0,
            alpha,
        ]
    )!
}

func drawIcon(size px: Int) -> NSBitmapImageRep {
    let s = CGFloat(px)
    let rep = NSBitmapImageRep(
        bitmapDataPlanes: nil,
        pixelsWide: px,
        pixelsHigh: px,
        bitsPerSample: 8,
        samplesPerPixel: 4,
        hasAlpha: true,
        isPlanar: false,
        colorSpaceName: .deviceRGB,
        bytesPerRow: 0,
        bitsPerPixel: 0
    )!
    rep.size = NSSize(width: s, height: s)

    NSGraphicsContext.saveGraphicsState()
    let ctx = NSGraphicsContext(bitmapImageRep: rep)!.cgContext
    let cs = CGColorSpace(name: CGColorSpace.sRGB)!

    // Flip to top-left origin so DropShape coordinates match SwiftUI directly.
    ctx.translateBy(x: 0, y: s)
    ctx.scaleBy(x: 1, y: -1)

    // Standard macOS Big Sur+ icon inset (~9.7% margin, continuous-feel rounded rect).
    let inset = s * (100.0 / 1024.0)
    let box = CGRect(x: inset, y: inset, width: s - 2 * inset, height: s - 2 * inset)
    let radius = box.width * 0.225
    let squircle = CGPath(roundedRect: box, cornerWidth: radius, cornerHeight: radius, transform: nil)

    // Subtle outer elevation shadow.
    ctx.saveGState()
    ctx.setShadow(offset: CGSize(width: 0, height: -s * 0.018), blur: s * 0.032, color: color(0x000000, alpha: 0.32))
    ctx.addPath(squircle)
    ctx.setFillColor(color(0x0E1222))
    ctx.fillPath()
    ctx.restoreGState()

    // Clip to squircle for background + glow + rim.
    ctx.saveGState()
    ctx.addPath(squircle)
    ctx.clip()

    // Stratos midnight gradient background.
    let bgGrad = CGGradient(
        colorsSpace: cs,
        colors: [color(0x1C233B), color(0x12172A), color(0x0B0E1A)] as CFArray,
        locations: [0.0, 0.55, 1.0]
    )!
    ctx.drawLinearGradient(
        bgGrad,
        start: CGPoint(x: box.minX, y: box.minY),
        end: CGPoint(x: box.maxX, y: box.maxY),
        options: []
    )

    // Soft ambient glow behind the mark.
    let glowGrad = CGGradient(
        colorsSpace: cs,
        colors: [color(0x6F63FF, alpha: 0.34), color(0x6F63FF, alpha: 0.10), color(0x6F63FF, alpha: 0.0)] as CFArray,
        locations: [0.0, 0.45, 1.0]
    )!
    let glowCenter = CGPoint(x: box.midX + box.width * 0.04, y: box.midY + box.height * 0.06)
    ctx.drawRadialGradient(
        glowGrad,
        startCenter: glowCenter,
        startRadius: 0,
        endCenter: glowCenter,
        endRadius: box.width * 0.58,
        options: []
    )

    // Subtle crisp glass inner rim.
    ctx.addPath(squircle)
    ctx.setStrokeColor(color(0xFFFFFF, alpha: 0.14))
    ctx.setLineWidth(max(1.0, s * 0.008))
    ctx.strokePath()

    // The mark: a speech bubble whose tail falls to the spot where the click
    // lands, with the voice as three bars inside it. 28 x 28 box, y down.
    let markSize = box.width * 0.74
    let origin = CGPoint(x: box.midX - markSize / 2, y: box.midY - markSize / 2)
    let k = markSize / 28.0
    func pt(_ x: CGFloat, _ y: CGFloat) -> CGPoint { CGPoint(x: origin.x + x * k, y: origin.y + y * k) }

    let bubble = CGMutablePath()
    let (l, r, t, b, c): (CGFloat, CGFloat, CGFloat, CGFloat, CGFloat) = (3, 25, 3.6, 18.6, 5.4)
    bubble.move(to: pt(l + c, t))
    bubble.addArc(tangent1End: pt(r, t), tangent2End: pt(r, b), radius: c * k)
    bubble.addArc(tangent1End: pt(r, b), tangent2End: pt(l, b), radius: c * k)
    bubble.addLine(to: pt(17.4, b))
    bubble.addLine(to: pt(14, 24.6))
    bubble.addLine(to: pt(10.6, b))
    bubble.addArc(tangent1End: pt(l, b), tangent2End: pt(l, t), radius: c * k)
    bubble.addArc(tangent1End: pt(l, t), tangent2End: pt(r, t), radius: c * k)
    bubble.closeSubpath()

    ctx.saveGState()
    ctx.setShadow(offset: CGSize(width: 0, height: -s * 0.02), blur: s * 0.045, color: color(0x5B5BFF, alpha: 0.45))
    ctx.addPath(bubble)
    ctx.setFillColor(color(0x7A6BFF))
    ctx.fillPath()
    ctx.restoreGState()

    ctx.saveGState()
    ctx.addPath(bubble)
    ctx.clip()
    let fill = CGGradient(
        colorsSpace: cs,
        colors: [color(0x9C8CFF), color(0x6F63FF), color(0x3F8CFF)] as CFArray,
        locations: [0.0, 0.5, 1.0]
    )!
    ctx.drawLinearGradient(fill, start: pt(3, 3), end: pt(25, 24), options: [.drawsAfterEndLocation])
    ctx.restoreGState()

    ctx.setFillColor(color(0xFFFFFF, alpha: 0.96))
    let half: CGFloat = 1.15
    for (x, h) in [(8.6, 2.0), (14.0, 4.3), (19.4, 2.0)] as [(CGFloat, CGFloat)] {
        let bar = CGRect(x: pt(x - half, 0).x, y: pt(0, 11.1 - h).y, width: 2 * half * k, height: 2 * h * k)
        ctx.addPath(CGPath(roundedRect: bar, cornerWidth: half * k, cornerHeight: half * k, transform: nil))
    }
    ctx.fillPath()

    ctx.restoreGState()  // unclip squircle
    NSGraphicsContext.restoreGraphicsState()
    return rep
}

let fm = FileManager.default
let tmpDir = URL(fileURLWithPath: NSTemporaryDirectory()).appendingPathComponent("Sayfall-\(ProcessInfo.processInfo.processIdentifier).iconset")
try? fm.removeItem(at: tmpDir)
try fm.createDirectory(at: tmpDir, withIntermediateDirectories: true)

// iconset names: icon_<pt>x<pt>.png and the 2x variant with an "@2x" suffix.
let specs: [(String, Int)] = [16, 32, 128, 256, 512].flatMap { pt in
    [1, 2].map { scale in ("icon_\(pt)x\(pt)\(scale == 2 ? "@" + "2x" : "").png", pt * scale) }
}

for (name, px) in specs {
    let rep = drawIcon(size: px)
    let data = rep.representation(using: .png, properties: [:])!
    try data.write(to: tmpDir.appendingPathComponent(name))
}

let outURL = URL(fileURLWithPath: outPath)
try fm.createDirectory(at: outURL.deletingLastPathComponent(), withIntermediateDirectories: true)

let proc = Process()
proc.executableURL = URL(fileURLWithPath: "/usr/bin/iconutil")
proc.arguments = ["-c", "icns", tmpDir.path, "-o", outURL.path]
try proc.run()
proc.waitUntilExit()
guard proc.terminationStatus == 0 else {
    fputs("iconutil failed with status \(proc.terminationStatus)\n", stderr)
    exit(1)
}

// Keep a 512px preview copy only if FREEFALL_ICON_PREVIEW is set.
if let preview = ProcessInfo.processInfo.environment["FREEFALL_ICON_PREVIEW"], !preview.isEmpty {
    try? fm.removeItem(atPath: preview)
    try fm.copyItem(at: tmpDir.appendingPathComponent("icon_512x512.png"), to: URL(fileURLWithPath: preview))
}

try? fm.removeItem(at: tmpDir)
print("wrote \(outURL.path)")
