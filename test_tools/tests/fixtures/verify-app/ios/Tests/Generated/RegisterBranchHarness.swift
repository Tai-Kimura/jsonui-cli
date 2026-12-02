// Branch-contract test harness for `register` — CONSUMER-OWNED.
import Foundation
import XCTest
@testable import VerifyApp

private let registerApiOrigin = URL(string: "https://api.verify-app.test")!

private struct NoSession: Session {
    func logout() {}
    func showUpgradeNotice() {}
}

/// The destinations passed to `navigate`, in order.
private final class NavigationLog {
    var destinations: [String] = []
}

private final class RegisterBranchHarness: BaseBranchHarness {
    private let model: RegisterViewModel
    private let log: NavigationLog

    init(model: RegisterViewModel, log: NavigationLog) {
        self.model = model
        self.log = log
        super.init(vm: model)
    }

    override var apiOrigin: URL? { registerApiOrigin }

    override func setState(_ state: [String: Any]) {
        for (name, value) in state {
            switch name {
            case "email": model.data.email = value as! String
            case "password": model.data.password = value as! String
            case "passwordStrength": model.data.passwordStrength = value as! String
            case "isSubmitting": model.data.isSubmitting = value as! Bool
            case "emailError": model.data.emailError = value as! String
            case "strengthTone": model.data.strengthTone = value as! String
            case "fieldErrorsVisibility": model.data.fieldErrorsVisibility = value as! String
            case "errorMessage": model.data.errorMessage = value as! String
            case "retryVisibility": model.data.retryVisibility = value as! String
            case "loginEmail": model.data.loginEmail = value as! String
            default: XCTFail("branch-harness: no data field named '\(name)'")
            }
        }
    }

    override func invoke(_ name: String, args: [Any]) {
        switch name {
        case "onSubmit": model.onSubmit()
        case "onEmailChanged": model.onEmailChanged(args[0] as! String)
        case "onPasswordChanged": model.onPasswordChanged(args[0] as! String)
        default: XCTFail("branch-harness: no method named '\(name)'")
        }
    }

    override func expectTransition(_ destination: String) {
        let last = log.destinations.last
        if last != destination {
            XCTFail("expected transition to '\(destination)', got '\(last ?? "none")'")
            return
        }
    }

    override func resolveString(_ key: String) -> String {
        "@" + key
    }
}

func createRegisterBranchHarness() -> BranchHarness {
    let log = NavigationLog()
    let client = ApiClient(baseURL: registerApiOrigin, session: NoSession())
    let data = RegisterData(
        email: "taro@example.com", password: "abc123!?wxyz", passwordStrength: "strong", isSubmitting: false,
        emailError: "", strengthTone: "", fieldErrorsVisibility: "", errorMessage: "", retryVisibility: "",
        loginEmail: ""
    )
    let vm = RegisterViewModel(
        data: data, useCase: RegisterUseCase(repository: UserRepository(client: client)),
        navigate: { destination in log.destinations.append(destination) }
    )
    return RegisterBranchHarness(model: vm, log: log)
}
