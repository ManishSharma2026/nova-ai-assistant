// ocr.swift — read text out of an image using macOS Vision.
//
//     swiftc -O ocr.swift -o readscreen
//     ./readscreen /path/to/image.png
//
// screen.py builds this automatically the first time it needs it.
//
// Why Vision rather than Tesseract or a cloud OCR: it is already on the
// machine, it is fast, it is free, and — the part that matters — the image
// never leaves the Mac. A screenshot is the most sensitive thing this
// assistant touches; sending one to a third party to read an error message
// would be a poor trade.

import Foundation
import Vision
import AppKit

guard CommandLine.arguments.count > 1 else {
    FileHandle.standardError.write("usage: readscreen <image>\n".data(using: .utf8)!)
    exit(1)
}

let path = CommandLine.arguments[1]
guard let image = NSImage(contentsOfFile: path),
      let cgImage = image.cgImage(forProposedRect: nil, context: nil, hints: nil) else {
    FileHandle.standardError.write("could not read image\n".data(using: .utf8)!)
    exit(1)
}

let request = VNRecognizeTextRequest()
request.recognitionLevel = .accurate
request.usesLanguageCorrection = true

do {
    try VNImageRequestHandler(cgImage: cgImage, options: [:]).perform([request])
} catch {
    FileHandle.standardError.write("OCR failed: \(error)\n".data(using: .utf8)!)
    exit(1)
}

guard let results = request.results else { exit(0) }

// Top to bottom, then left to right. Vision returns observations in no
// useful order, and reading a stack trace out of sequence is worse than not
// reading it at all. Origin is bottom-left, hence the flipped comparison.
let sorted = results.sorted { a, b in
    let dy = abs(a.boundingBox.midY - b.boundingBox.midY)
    if dy > 0.012 { return a.boundingBox.midY > b.boundingBox.midY }
    return a.boundingBox.minX < b.boundingBox.minX
}

var lines: [String] = []
var lastY: CGFloat = -1

for obs in sorted {
    guard let top = obs.topCandidates(1).first, top.confidence > 0.3 else { continue }
    let y = obs.boundingBox.midY
    // Same visual row -> same output line, so labels stay next to values.
    if lastY >= 0 && abs(y - lastY) < 0.012, !lines.isEmpty {
        lines[lines.count - 1] += "  " + top.string
    } else {
        lines.append(top.string)
    }
    lastY = y
}

print(lines.joined(separator: "\n"))
