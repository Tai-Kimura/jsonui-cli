import Foundation
import XCTest
@testable import VerifyApp

/// Answers every request with `status` and an empty body.
nonisolated final class StatusURLProtocol: URLProtocol {
    nonisolated(unsafe) static var status = 200

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        let response = HTTPURLResponse(url: request.url!, statusCode: Self.status, httpVersion: nil, headerFields: nil)!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data())
        client?.urlProtocolDidFinishLoading(self)
    }

    override func stopLoading() {}
}

private final class CountingSession: Session {
    var logouts = 0
    var upgradeNotices = 0

    func logout() {
        logouts += 1
    }

    func showUpgradeNotice() {
        upgradeNotices += 1
    }
}

nonisolated final class ApiClientContractTests: XCTestCase {
    override func setUp() {
        super.setUp()
        URLProtocol.registerClass(StatusURLProtocol.self)
    }

    override func tearDown() {
        URLProtocol.unregisterClass(StatusURLProtocol.self)
        super.tearDown()
    }

    /// POST through a stub that answers `status`; the client must throw ApiError.
    @MainActor private func postAnswered(_ status: Int, session: CountingSession) async {
        StatusURLProtocol.status = status
        let client = ApiClient(baseURL: URL(string: "https://api.verify-app.test")!, session: session)
        do {
            try await client.post("/members", body: ["email": "taro@example.com", "password": "abc123!?wxyz"])
            XCTFail("expected ApiError")
        } catch let error as ApiError {
            XCTAssertEqual(error.status, status)
        } catch {
            XCTFail("expected ApiError, got \(error)")
        }
    }

    @MainActor func test_unauthorized_logs_out() async {
        let session = CountingSession()
        await postAnswered(401, session: session)
        XCTAssertEqual(session.logouts, 1)
    }

    @MainActor func test_upgrade_required_shows_notice() async {
        let session = CountingSession()
        await postAnswered(426, session: session)
        XCTAssertEqual(session.upgradeNotices, 1)
    }
}
