import XCTest
@testable import VerifyApp

nonisolated final class PasswordStrengthContractTests: XCTestCase {
    @MainActor func test_empty_is_none() {
        XCTAssertEqual(PasswordStrength.of(""), "none")
    }

    @MainActor func test_letters_only_is_weak() {
        XCTAssertEqual(PasswordStrength.of("abcdefgh"), "weak")
    }

    @MainActor func test_alnum_is_medium() {
        XCTAssertEqual(PasswordStrength.of("abc12345"), "medium")
    }

    @MainActor func test_alnum_symbol_is_strong() {
        XCTAssertEqual(PasswordStrength.of("abc123!?wxyz"), "strong")
    }
}
