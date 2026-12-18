#!/usr/bin/env swift
// Generate OpenDive's AppIcon.icns: the pointer, a black caption box pulled out to
// a point with the three voice bars inside, on yellow. Flat, like a subtitle.
// Usage: swift app/scripts/make_icon.swift [output.icns]
import AppKit

let outPath = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : "app/Resources/AppIcon.icns"
let yellow = CGColor(srgbRed: 1, green: 0xDD / 255.0, blue: 0, alpha: 1)

func draw(size px: Int) -> NSBitmapImageRep {
    let s = CGFloat(px)
    let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: px, pixelsHigh: px, bitsPerSample: 8, samplesPerPixel: 4,
                               hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
    NSGraphicsContext.saveGraphicsState()
    defer { NSGraphicsContext.restoreGraphicsState() }
    let ctx = NSGraphicsContext(bitmapImageRep: rep)!.cgContext
    ctx.translateBy(x: 0, y: s)
    ctx.scaleBy(x: 1, y: -1)

    // The standard macOS icon plate: about 10% margin.
    let box = CGRect(x: s * 100 / 1024, y: s * 100 / 1024, width: s * 824 / 1024, height: s * 824 / 1024)
    let plate = CGPath(roundedRect: box, cornerWidth: box.width * 0.225, cornerHeight: box.width * 0.225, transform: nil)
    ctx.saveGState()
    ctx.setShadow(offset: CGSize(width: 0, height: -s * 0.012), blur: s * 0.024, color: CGColor(gray: 0, alpha: 0.3))
    ctx.addPath(plate)
    ctx.setFillColor(yellow)
    ctx.fillPath()
    ctx.restoreGState()

    // PointerShape (BuddyViews.swift), in its 28 pt box, optically centred on the plate.
    let k = box.width * 0.80 / 28
    let o = CGPoint(x: box.midX - 15.4 * k, y: box.midY - 14.1 * k)
    func p(_ x: CGFloat, _ y: CGFloat) -> CGPoint { CGPoint(x: o.x + x * k, y: o.y + y * k) }
    let mark = CGMutablePath()
    mark.move(to: p(3, 3))
    mark.addLine(to: p(14.5, 7.4))
    mark.addArc(tangent1End: p(27.2, 7.4), tangent2End: p(27.2, 24.6), radius: 3.0 * k)
    mark.addArc(tangent1End: p(27.2, 24.6), tangent2End: p(7, 24.6), radius: 3.0 * k)
    mark.addArc(tangent1End: p(7, 24.6), tangent2End: p(7, 14.5), radius: 3.0 * k)
    mark.addLine(to: p(7, 14.5))
    mark.closeSubpath()
    ctx.setFillColor(CGColor(gray: 0, alpha: 1))
    ctx.addPath(mark)
    ctx.fillPath()

    ctx.setFillColor(yellow)
    for (i, h) in [5.0, 10.4, 5.0].enumerated() {
        let w: CGFloat = 2.5
        let bar = CGRect(x: p(17.1 + CGFloat(i - 1) * 4.5 - w / 2, 0).x, y: p(0, 16 - h / 2).y, width: w * k, height: h * k)
        ctx.addPath(CGPath(roundedRect: bar, cornerWidth: w * k / 2, cornerHeight: w * k / 2, transform: nil))
    }
    ctx.fillPath()
    return rep
}

let fm = FileManager.default
let tmp = URL(fileURLWithPath: NSTemporaryDirectory()).appendingPathComponent("OpenDive-\(ProcessInfo.processInfo.processIdentifier).iconset")
try? fm.removeItem(at: tmp)
try fm.createDirectory(at: tmp, withIntermediateDirectories: true)
defer { try? fm.removeItem(at: tmp) }
for pt in [16, 32, 128, 256, 512] {
    for scale in [1, 2] {
        let name = "icon_\(pt)x\(pt)\(scale == 2 ? "@" + "2x" : "").png"
        try draw(size: pt * scale).representation(using: .png, properties: [:])!.write(to: tmp.appendingPathComponent(name))
    }
}
let out = URL(fileURLWithPath: outPath)
try fm.createDirectory(at: out.deletingLastPathComponent(), withIntermediateDirectories: true)
let proc = Process()
proc.executableURL = URL(fileURLWithPath: "/usr/bin/iconutil")
proc.arguments = ["-c", "icns", tmp.path, "-o", out.path]
try proc.run()
proc.waitUntilExit()
guard proc.terminationStatus == 0 else {
    fputs("iconutil failed with status \(proc.terminationStatus)\n", stderr)
    exit(1)
}
if let preview = ProcessInfo.processInfo.environment["OPENDIVE_ICON_PREVIEW"], !preview.isEmpty {
    try draw(size: 512).representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: preview))
}
print("wrote \(out.path)")
