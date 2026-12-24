import XCTest
@testable import JarvisShellCore

final class SignalTests: XCTestCase {
    private func lit(_ s: OrbStateName, at t: Double? = nil) -> Int {
        StripPattern.levels(s, at: t).filter { $0 > 0.5 }.count
    }

    func testEveryStateHasAFullGrid() {
        let all: [OrbStateName] = [.booting, .idle, .listening, .transcribing, .thinking, .confirming, .speaking,
                                   .followUp, .announcing, .paused, .resuming, .error]
        for s in all {
            for t in [nil, 0.0, 0.37, 5.2] {
                let v = StripPattern.levels(s, at: t)
                XCTAssertEqual(v.count, 75)
                XCTAssertTrue(v.allSatisfy { $0 >= 0 && $0 <= 1 }, "\(s) out of range at \(String(describing: t))")
            }
        }
    }

    func testStillFramesDrawTheirShapes() {
        XCTAssertEqual(lit(.idle), 1)                     // one breathing light
        XCTAssertEqual(lit(.confirming), 7)               // the question mark
        XCTAssertEqual(lit(.error), 4)                    // the exclamation mark
        XCTAssertEqual(lit(.paused), 10)                  // two bars
        XCTAssertEqual(lit(.followUp), 2)                 // the two end lights
        XCTAssertGreaterThan(lit(.listening), 15)
    }

    func testColourRules() {
        XCTAssertEqual(StripPattern.ink(.confirming), .amber)
        XCTAssertEqual(StripPattern.ink(.error), .red)
        XCTAssertEqual(StripPattern.ink(.speaking), .light)
        XCTAssertEqual(StripPattern.ink(.announcing), .light)  // urgent-sounding, still white
        XCTAssertEqual(StripPattern.ink(.speaking, muted: true), .grey)
        XCTAssertEqual(StripPattern.levels(.speaking, muted: true, at: 1), StripPattern.levels(.paused, at: 1))
    }

    func testMotionChangesOverTimeButPausedStaysStill() {
        XCTAssertNotEqual(StripPattern.levels(.thinking, at: 0.1), StripPattern.levels(.thinking, at: 0.9))
        XCTAssertNotEqual(StripPattern.levels(.listening, at: 0.1), StripPattern.levels(.listening, at: 0.45))
        XCTAssertEqual(StripPattern.levels(.paused, at: 0.1), StripPattern.levels(.paused, at: 0.9))
    }

    func testKeyframesInterpolate() {
        XCTAssertEqual(StripPattern.sample(StripPattern.breath, 0.25), 0.61, accuracy: 0.001)
        XCTAssertEqual(StripPattern.phase(2.5, dur: 1, delay: 0), 0.5, accuracy: 1e-9)
        XCTAssertEqual(StripPattern.phase(0, dur: 2, delay: -0.5), 0.25, accuracy: 1e-9)
    }

    func testDotFont() {
        XCTAssertTrue(DotFont.supports("26°"))
        XCTAssertTrue(DotFont.supports("10:00"))
        XCTAssertTrue(DotFont.supports("41%"))
        XCTAssertFalse(DotFont.supports("$4.20"))
        XCTAssertFalse(DotFont.supports(""))
        XCTAssertEqual(DotFont.cells("1").width, 5)
        XCTAssertEqual(DotFont.cells("10").width, 11)
        XCTAssertEqual(DotFont.cells(":").lit.count, 2)
    }
}
