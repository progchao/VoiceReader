#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
SVG_FILE="$SCRIPT_DIR/icon.svg"
BUILD_DIR="$SCRIPT_DIR/../build"
ICONSET_DIR="$BUILD_DIR/AppIcon.iconset"
ICNS_OUT="$BUILD_DIR/AppIcon.icns"
BASE_PNG="$BUILD_DIR/icon_1024.png"

mkdir -p "$ICONSET_DIR"

# 使用 macOS 原生 Swift + WebKit/AppKit 将纯矢量 SVG 高清渲染为 1024x1024 PNG
swift - "$SVG_FILE" "$BASE_PNG" << 'SWIFT'
import AppKit
import Foundation

let args = CommandLine.arguments
let svgPath = args[1]
let outPath = args[2]

guard let img = NSImage(contentsOfFile: svgPath) else {
    fputs("Failed to load SVG: \(svgPath)\n", stderr)
    exit(1)
}

let size = NSSize(width: 1024, height: 1024)
let rep = NSBitmapImageRep(
    bitmapDataPlanes: nil,
    pixelsWide: Int(size.width),
    pixelsHigh: Int(size.height),
    bitsPerSample: 8,
    samplesPerPixel: 4,
    hasAlpha: true,
    isPlanar: false,
    colorSpaceName: .deviceRGB,
    bytesPerRow: 0,
    bitsPerPixel: 0
)!
rep.size = size

NSGraphicsContext.saveGraphicsState()
NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
NSColor.clear.set()
NSRect(origin: .zero, size: size).fill()
img.draw(in: NSRect(origin: .zero, size: size), from: .zero, operation: .sourceOver, fraction: 1.0)
NSGraphicsContext.restoreGraphicsState()

guard let pngData = rep.representation(using: .png, properties: [:]) else {
    fputs("Failed to encode PNG\n", stderr)
    exit(1)
}
try pngData.write(to: URL(fileURLWithPath: outPath))
SWIFT

# 生成标准 macOS 多分辨率 iconset
for sz in 16 32 128 256 512; do
    sips -z "$sz" "$sz" "$BASE_PNG" --out "$ICONSET_DIR/icon_${sz}x${sz}.png" >/dev/null
    sz2=$((sz * 2))
    sips -z "$sz2" "$sz2" "$BASE_PNG" --out "$ICONSET_DIR/icon_${sz}x${sz}@2x.png" >/dev/null
done

iconutil -c icns "$ICONSET_DIR" -o "$ICNS_OUT"
echo "Generated $ICNS_OUT"
