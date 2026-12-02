import Foundation

struct ApiError: Error {
    let status: Int
}

protocol Session {
    func logout()
    func showUpgradeNotice()
}

final class ApiClient {
    private let baseURL: URL
    private let session: any Session

    init(baseURL: URL, session: any Session) {
        self.baseURL = baseURL
        self.session = session
    }

    func post(_ path: String, body: [String: String]) async throws {
        var request = URLRequest(url: baseURL.appendingPathComponent(path))
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONSerialization.data(withJSONObject: body)
        let (_, response) = try await URLSession.shared.data(for: request)
        let status = (response as! HTTPURLResponse).statusCode
        if status == 401 {
            session.logout()
        }
        if status == 426 {
            session.showUpgradeNotice()
        }
        if !(200...299).contains(status) {
            throw ApiError(status: status)
        }
    }
}
