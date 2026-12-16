// Branch-contract test harness for `feed` — CONSUMER-OWNED.
import Foundation
import XCTest
@testable import LateFeed

func createFeedBranchHarness() -> BranchHarness {
  let vm = FeedViewModel(data: FeedData(), repository: FeedRepository(base: URL(string: "https://feed.example.test")!))
  return FeedBranchHarness(vm: vm)
}

final class FeedBranchHarness: BaseBranchHarness {
  private var feed: FeedViewModel { vm as! FeedViewModel }

  override func readField(_ name: String) -> Any? {
    switch name {
    case "status": return feed.data.status
    case "offline": return feed.data.offline
    case "loading": return feed.data.loading
    default: XCTFail("branch-harness: no data field named '\(name)'"); return nil
    }
  }

  override func setState(_ state: [String: Any]) {
    for (name, value) in state {
      switch name {
      case "status": feed.data.status = value as! String
      case "offline": feed.data.offline = value as! Bool
      case "loading": feed.data.loading = value as! Bool
      default: XCTFail("branch-harness: no data field named '\(name)'")
      }
    }
  }

  override func invoke(_ name: String, args: [Any]) {
    switch name {
    case "onRefresh": feed.onRefresh()
    default: XCTFail("branch-harness: no method named '\(name)'")
    }
  }

  override func expectTransition(_ destination: String) {
    XCTFail("expected transition to '\(destination)', got 'none'")
  }

  override func resolveString(_ key: String) -> String { "@" + key }

  /// For the fixture's own test only: with JSONUI_SETTLE_PROBE set, one line per row — the quiet its wait before
  /// the act ended with, and how many loadFeed calls its window counted. Runs before the recorder is let go.
  override func tearDown() {
    guard let path = ProcessInfo.processInfo.environment["JSONUI_SETTLE_PROBE"] else { return }
    let quiet = BranchDeliveries.shared.lastBeforeActQuietMs.map(String.init) ?? "nil"
    let count = BranchURLProtocol.recorder?.countFor("loadFeed") ?? -1
    let line = "\(quiet) \(count)\n"
    if let h = FileHandle(forWritingAtPath: path) {
      h.seekToEndOfFile(); h.write(line.data(using: .utf8)!); h.closeFile()
    }
  }
}
