#!/usr/bin/env swift
import Foundation
import PDFKit
import AppKit

// Usage: swift render_pdf_pages.swift <pdf_path> <output_dir> <label:page_1based> [...]
// Example: swift render_pdf_pages.swift paper.pdf ./figures Fig1:20 Fig2:22

let args = CommandLine.arguments
guard args.count >= 4 else {
    fputs("Usage: swift render_pdf_pages.swift <pdf_path> <output_dir> <label:page_1based> [...]\n", stderr)
    exit(1)
}

let pdfPath = args[1]
let outputDir = args[2]
let specs = Array(args[3...])

let fileManager = FileManager.default
try fileManager.createDirectory(atPath: outputDir, withIntermediateDirectories: true)

guard let doc = PDFDocument(url: URL(fileURLWithPath: pdfPath)) else {
    fputs("Error: Unable to open PDF at \(pdfPath)\n", stderr)
    exit(1)
}

let scale: CGFloat = 2.0 // ~144-150 DPI crisp output

for spec in specs {
    let parts = spec.split(separator: ":")
    guard parts.count == 2, let pageNum = Int(parts[1]), pageNum >= 1, pageNum <= doc.pageCount else {
        fputs("Warning: Skipping invalid spec '\(spec)' (page count: \(doc.pageCount))\n", stderr)
        continue
    }
    let label = String(parts[0])
    guard let page = doc.page(at: pageNum - 1) else { continue }
    let mediaBox = page.bounds(for: .mediaBox)
    let width = Int(mediaBox.width * scale)
    let height = Int(mediaBox.height * scale)

    guard let rep = NSBitmapImageRep(
        bitmapDataPlanes: nil,
        pixelsWide: width,
        pixelsHigh: height,
        bitsPerSample: 8,
        samplesPerPixel: 4,
        hasAlpha: true,
        isPlanar: false,
        colorSpaceName: .deviceRGB,
        bytesPerRow: 0,
        bitsPerPixel: 0
    ) else { continue }

    NSGraphicsContext.saveGraphicsState()
    if let ctx = NSGraphicsContext(bitmapImageRep: rep) {
        NSGraphicsContext.current = ctx
        let cgCtx = ctx.cgContext
        cgCtx.setFillColor(NSColor.white.cgColor)
        cgCtx.fill(CGRect(x: 0, y: 0, width: width, height: height))
        cgCtx.scaleBy(x: scale, y: scale)
        page.draw(with: .mediaBox, to: cgCtx)
    }
    NSGraphicsContext.restoreGraphicsState()

    if let pngData = rep.representation(using: .png, properties: [:]) {
        let outPath = (outputDir as NSString).appendingPathComponent("\(label).png")
        try pngData.write(to: URL(fileURLWithPath: outPath))
        print("Rendered page \(pageNum) -> \(outPath)")
    }
}
