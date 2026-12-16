import Foundation

/// The screen's data, read and written from the view model's own thread and the test's.
nonisolated public final class FeedData: @unchecked Sendable {
  private let lock = NSLock()
  private var _status = "", _offline = false, _loading = false
  public init() {}
  public var status: String {
    get { lock.lock(); defer { lock.unlock() }; return _status }
    set { lock.lock(); _status = newValue; lock.unlock() }
  }
  public var offline: Bool {
    get { lock.lock(); defer { lock.unlock() }; return _offline }
    set { lock.lock(); _offline = newValue; lock.unlock() }
  }
  public var loading: Bool {
    get { lock.lock(); defer { lock.unlock() }; return _loading }
    set { lock.lock(); _loading = newValue; lock.unlock() }
  }
}

nonisolated public final class FeedRepository: @unchecked Sendable {
  private let base: URL
  public init(base: URL) { self.base = base }

  /// true when the server answered 2xx. A session from URLSessionConfiguration.default, as an app's stack builds it.
  public func loadFeed() -> Bool {
    let session = URLSession(configuration: .default)
    defer { session.finishTasksAndInvalidate() }
    let done = DispatchSemaphore(value: 0)
    let ok = Answer()
    session.dataTask(with: base.appendingPathComponent("feed")) { _, response, _ in
      ok.value = ((response as? HTTPURLResponse)?.statusCode).map { (200..<300).contains($0) } ?? false
      done.signal()
    }.resume()
    done.wait()
    return ok.value
  }
}

nonisolated final class Answer: @unchecked Sendable {
  private let lock = NSLock()
  private var _value = false
  var value: Bool {
    get { lock.lock(); defer { lock.unlock() }; return _value }
    set { lock.lock(); _value = newValue; lock.unlock() }
  }
}

/// Loads the feed once by itself, START_DELAY_MS after it is made, on its own thread — the same request onRefresh
/// sends. START_DELAY_MS is past the runtime's SETUP_QUIET_MS (100) and before its QUIET_MS (400).
nonisolated public final class FeedViewModel: @unchecked Sendable {
  public static let startDelayMs = 250
  public let data: FeedData
  private let repository: FeedRepository

  public init(data: FeedData, repository: FeedRepository) {
    self.data = data
    self.repository = repository
    Thread { [self] in
      Thread.sleep(forTimeInterval: Double(FeedViewModel.startDelayMs) / 1000)
      load()
    }.start()
  }

  public func onRefresh() {
    if data.offline {
      data.status = "offline"
      return
    }
    if data.loading { return }
    Thread { [self] in load() }.start()
  }

  private func load() {
    data.loading = true
    data.status = repository.loadFeed() ? "ready" : "failed"
    data.loading = false
  }
}
