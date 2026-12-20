import Foundation
import Vision
import ImageIO

struct InputFrame: Decodable { let file: String; let time: Double }
struct Box: Encodable { let x: Double; let y: Double; let width: Double; let height: Double }
struct Line: Encodable { let text: String; let confidence: Float; let box: Box }
struct FrameResult: Encodable { let file: String; let time: Double; let lines: [Line]; let error: String? }
struct Result: Encodable { let engine: String; let languages: [String]; let frames: [FrameResult] }

func quality(_ line: Line) -> Float {
    let hasHan = line.text.unicodeScalars.contains { (0x3400...0x9fff).contains(Int($0.value)) }
    let hasCyrillic = line.text.unicodeScalars.contains { (0x0400...0x052f).contains(Int($0.value)) }
    return line.confidence + (hasHan || hasCyrillic ? 0.15 : 0)
}

func sameLine(_ a: Box, _ b: Box) -> Bool {
    let overlap = max(0, min(a.x+a.width, b.x+b.width)-max(a.x, b.x))
    return abs(a.y+a.height/2-b.y-b.height/2) < max(a.height, b.height)*0.65
        && overlap > min(a.width, b.width)*0.4
}

do {
    guard CommandLine.arguments.count == 3 else {
        throw NSError(domain: "Usage: vision_ocr manifest.json output.json", code: 1)
    }
    let manifest = URL(fileURLWithPath: CommandLine.arguments[1])
    let root = manifest.deletingLastPathComponent()
    let inputs = try JSONDecoder().decode([InputFrame].self, from: Data(contentsOf: manifest))
    let supported = try VNRecognizeTextRequest().supportedRecognitionLanguages()
    let languages = ["ru-RU", "zh-Hans", "en-US"].filter { supported.contains($0) }
    let passes = [["ru-RU", "en-US"], ["zh-Hans", "en-US"]].map { $0.filter { supported.contains($0) } }
    var results: [FrameResult] = []
    for frame in inputs {
        let value: FrameResult = autoreleasepool {
            do {
                var lines: [Line] = []
                for pass in passes {
                    let request = VNRecognizeTextRequest()
                    request.recognitionLevel = .accurate
                    request.recognitionLanguages = pass
                    request.usesLanguageCorrection = false
                    request.minimumTextHeight = 0.008
                    let handler = VNImageRequestHandler(url: root.appendingPathComponent(frame.file), options: [:])
                    try handler.perform([request])
                    for observation in request.results ?? [] {
                        guard let text = observation.topCandidates(1).first else { continue }
                        let r = observation.boundingBox
                        let line = Line(text: text.string, confidence: text.confidence,
                                        box: Box(x: r.minX, y: 1-r.maxY, width: r.width, height: r.height))
                        if let index = lines.firstIndex(where: { sameLine($0.box, line.box) }) {
                            if quality(line) > quality(lines[index]) { lines[index] = line }
                        } else { lines.append(line) }
                    }
                }
                lines.sort { $0.box.y < $1.box.y }
                return FrameResult(file: frame.file, time: frame.time, lines: lines, error: nil)
            } catch {
                return FrameResult(file: frame.file, time: frame.time, lines: [], error: String(describing: error))
            }
        }
        results.append(value)
    }
    let output = Result(engine: "Apple Vision (on-device)", languages: languages, frames: results)
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
    try encoder.encode(output).write(to: URL(fileURLWithPath: CommandLine.arguments[2]))
} catch {
    fputs("\(error)\n", stderr)
    exit(1)
}
