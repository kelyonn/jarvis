import Foundation

/// The Signal strip: 15 × 5 lights that replace the orb. Every daemon state has its own pattern and motion.
/// Pure maths so it can be tested; the Shell draws it.
public enum StripPattern {
    public static let cols = 15, rows = 5
    /// Light centres in the 150 × 44 design box (scale to the drawn size).
    public static let size = (width: 150.0, height: 44.0)
    public static func centre(col c: Int, row r: Int) -> (x: Double, y: Double) { (26 + Double(c) * 7, 8 + Double(r) * 7) }

    public enum Ink: Equatable { case light, amber, red, grey }

    /// Amber only when it needs your OK, red only when something broke, grey when off.
    public static func ink(_ s: OrbStateName, muted: Bool = false) -> Ink {
        if muted { return .grey }
        switch s {
        case .confirming: return .amber
        case .error: return .red
        case .booting, .paused: return .grey
        default: return .light
        }
    }

    private static let question = [".###.", "#...#", "...#.", ".....", "..#.."]
    private static let bang = ["..#..", "..#..", "..#..", ".....", "..#.."]
    private static let pause = [".#.#.", ".#.#.", ".#.#.", ".#.#.", ".#.#."]
    private static let listenH = [1, 1, 3, 2, 5, 3, 4, 5, 2, 3, 1, 4, 2, 1, 1]
    private static let speakH = [1, 2, 3, 5, 3, 2, 4, 5, 4, 2, 3, 5, 3, 2, 1]

    private static func shape(_ rows: [String], _ c: Int, _ r: Int) -> Bool {
        let i = c - 5
        guard i >= 0, i < 5 else { return false }
        return Array(rows[r])[i] == "#"
    }

    static func seed(_ i: Int) -> Double {
        let x = sin(Double(i) * 12.9898 + 78.233) * 43758.5453
        return x - floor(x)
    }

    /// Piecewise-linear keyframes: (position 0...1, opacity).
    typealias Frames = [(Double, Double)]
    static let k0: Frames = [(0, 0.45), (0.25, 1), (0.75, 1), (1, 0.45)]
    static let k1: Frames = [(0, 0.08), (0.15, 0.08), (0.30, 1), (0.65, 1), (0.80, 0.08), (1, 0.08)]
    static let k2: Frames = [(0, 0.08), (0.30, 0.08), (0.42, 1), (0.52, 1), (0.62, 0.08), (1, 0.08)]
    static let sweep: Frames = [(0, 0.06), (0.06, 1), (0.22, 0.22), (0.40, 0.06), (1, 0.06)]
    static let fill: Frames = [(0, 0.08), (0.08, 1), (0.70, 1), (0.85, 0.08), (1, 0.08)]
    static let breath: Frames = [(0, 0.22), (0.5, 1), (1, 0.22)]

    static func sample(_ f: Frames, _ p: Double) -> Double {
        for i in 1..<f.count where p <= f[i].0 {
            let (a, va) = f[i - 1], (b, vb) = f[i]
            return b > a ? va + (vb - va) * (p - a) / (b - a) : vb
        }
        return f.last!.1
    }

    /// Phase of a looping animation `dur` seconds long that started `delay` seconds into the loop's timeline.
    static func phase(_ t: Double, dur: Double, delay: Double) -> Double {
        let x = (t - delay) / dur
        return x - floor(x)
    }

    /// Opacity of each light, index `col * rows + row`. `t == nil` gives the still frame (Reduce Motion).
    public static func levels(_ s: OrbStateName, muted: Bool = false, at t: Double?) -> [Double] {
        var out = [Double](repeating: 0.07, count: cols * rows)
        for c in 0..<cols {
            for r in 0..<rows {
                let k = abs(r - 2)
                var still = 0.07
                var moving: ((Double) -> Double)?
                switch muted ? OrbStateName.paused : s {
                case .listening, .speaking:
                    let h = s == .speaking ? speakH : listenH
                    still = k * 2 < h[c] ? 1 : 0.08
                    let dur = (s == .speaking ? 0.95 : 0.7) + seed(c) * 0.5
                    let delay = -seed(c + 9) * dur
                    let f = k == 0 ? k0 : k == 1 ? k1 : k2
                    moving = { sample(f, phase($0, dur: dur, delay: delay)) }
                case .thinking:
                    still = c == 9 ? 1 : c == 8 ? 0.5 : c == 7 ? 0.25 : 0.06
                    moving = { sample(sweep, phase($0, dur: 1.6, delay: Double(c) * 0.07 - 1.6)) }
                case .transcribing:
                    still = r == 2 ? 0.25 + 0.75 * Double(c % 5) / 4 : 0.06
                    if r == 2 { moving = { sample(fill, phase($0, dur: 2.2, delay: Double(c) * 0.08 - 2.2)) } }
                case .idle:
                    let mid = c == 7 && r == 2
                    still = mid ? 0.9 : 0.06
                    if mid { moving = { sample(breath, phase($0, dur: 3.2, delay: 0)) } }
                case .confirming:
                    let on = shape(question, c, r)
                    still = on ? 1 : 0.07
                    if on { moving = { sample(breath, phase($0, dur: 2.4, delay: 0)) } }
                case .error:
                    let on = shape(bang, c, r)
                    still = on ? 1 : 0.07
                    if on { moving = { phase($0, dur: 1.2, delay: 0) < 0.5 ? 1 : 0.18 } }
                case .paused:
                    still = shape(pause, c, r) ? 1 : 0.08
                case .followUp:
                    let end = r == 2 && (c == 0 || c == 14)
                    still = end ? 1 : (c == 7 && r == 2 ? 0.5 : 0.06)
                    if end { moving = { sample(breath, phase($0, dur: 1.8, delay: 0)) } }
                case .announcing:
                    still = r == 2 ? 1 : (c == 7 ? 0.7 : 0.06)
                    if r == 2 || c == 7 { moving = { sample(sweep, phase($0, dur: 1.4, delay: Double(abs(c - 7)) * 0.06 - 1.4)) } }
                case .booting:
                    still = r == 2 && c < 6 ? 1 : 0.08
                    if r == 2 { moving = { sample(fill, phase($0, dur: 1.8, delay: Double(c) * 0.06 - 1.8)) } }
                case .resuming:
                    still = r == 2 && c > 5 ? 1 : 0.08
                    if r == 2 { moving = { sample(fill, phase($0, dur: 1.8, delay: Double(abs(c - 7)) * 0.08 - 1.8)) } }
                }
                out[c * rows + r] = t.flatMap { moving?($0) } ?? still
            }
        }
        return out
    }

    /// The menu bar glyph: three bar heights (out of 6 pt) for a 20 × 12 pt capsule.
    public static func glyphBars(_ s: OrbStateName, muted: Bool = false) -> [Double] {
        if muted { return [6, 1.6, 6] }
        switch s {
        case .listening, .speaking, .followUp, .announcing: return [3.2, 6, 3.2]
        case .thinking, .transcribing: return [1.6, 3.2, 6]
        case .confirming: return [6, 6, 6]
        case .error: return [1.6, 6, 1.6]
        case .paused: return [6, 1.6, 6]
        default: return [1.6, 1.6, 1.6]
        }
    }
}

/// A 5 × 7 dot-matrix face for big numbers (times, temperatures, percentages), drawn as lights like the strip.
public enum DotFont {
    public static let height = 7
    static let glyphs: [Character: [String]] = [
        "0": ["01110", "10001", "10011", "10101", "11001", "10001", "01110"],
        "1": ["00100", "01100", "00100", "00100", "00100", "00100", "01110"],
        "2": ["01110", "10001", "00001", "00010", "00100", "01000", "11111"],
        "3": ["11111", "00010", "00100", "00010", "00001", "10001", "01110"],
        "4": ["00010", "00110", "01010", "10010", "11111", "00010", "00010"],
        "5": ["11111", "10000", "11110", "00001", "00001", "10001", "01110"],
        "6": ["00110", "01000", "10000", "11110", "10001", "10001", "01110"],
        "7": ["11111", "00001", "00010", "00100", "01000", "01000", "01000"],
        "8": ["01110", "10001", "10001", "01110", "10001", "10001", "01110"],
        "9": ["01110", "10001", "10001", "01111", "00001", "00010", "01100"],
        ":": ["0", "1", "0", "0", "0", "1", "0"],
        ".": ["0", "0", "0", "0", "0", "0", "1"],
        ",": ["0", "0", "0", "0", "0", "1", "1"],
        "°": ["010", "101", "010", "000", "000", "000", "000"],
        "%": ["11001", "11010", "00010", "00100", "01000", "01011", "10011"],
        "-": ["000", "000", "000", "111", "000", "000", "000"],
        "−": ["000", "000", "000", "111", "000", "000", "000"],
        "+": ["000", "000", "010", "111", "010", "000", "000"],
        " ": ["00", "00", "00", "00", "00", "00", "00"],
    ]

    public static func supports(_ s: String) -> Bool { !s.isEmpty && s.allSatisfy { glyphs[$0] != nil } }

    /// Lit cells as (column, row), with the total width in cells (one blank column between characters).
    public static func cells(_ s: String) -> (width: Int, lit: [(Int, Int)]) {
        var x = 0
        var lit: [(Int, Int)] = []
        for ch in s {
            guard let g = glyphs[ch] else { continue }
            for (r, row) in g.enumerated() {
                for (c, bit) in row.enumerated() where bit == "1" { lit.append((x + c, r)) }
            }
            x += g[0].count + 1
        }
        return (max(0, x - 1), lit)
    }
}
