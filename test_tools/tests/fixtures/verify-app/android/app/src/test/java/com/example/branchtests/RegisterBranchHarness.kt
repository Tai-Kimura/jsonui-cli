// Branch-contract test harness for `register` — CONSUMER-OWNED.
package com.example.branchtests

import com.example.verifyapp.ApiClient
import com.example.verifyapp.RegisterData
import com.example.verifyapp.RegisterUseCase
import com.example.verifyapp.RegisterViewModel
import com.example.verifyapp.Session
import com.example.verifyapp.UserRepository
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.test.TestDispatcher

fun createRegisterBranchHarness(baseUrl: String, dispatcher: TestDispatcher): BranchHarness {
    val navigations = mutableListOf<String>()
    val session = object : Session {
        override fun logout() {}
        override fun showUpgradeNotice() {}
    }
    val data = RegisterData(
        email = "taro@example.com", password = "abc123!?wxyz", passwordStrength = "strong", isSubmitting = false,
        emailError = "", strengthTone = "", fieldErrorsVisibility = "", errorMessage = "", retryVisibility = "",
        loginEmail = "",
    )
    // The runtime passes server.url("/"), which ends with "/". ApiClient builds baseUrl + path and
    // every path starts with "/", so the request would go to "//members" and match no declared
    // route (answered 599). Drop the trailing "/" before handing it to ApiClient.
    val client = ApiClient(baseUrl.removeSuffix("/"), session)
    val vm = RegisterViewModel(data, RegisterUseCase(UserRepository(client)), CoroutineScope(dispatcher)) { destination ->
        navigations.add(destination)
    }
    return object : BaseBranchHarness(vm, dispatcher) {
        override fun readField(name: String): Any? = when (name) {
            "email" -> vm.data.email
            "password" -> vm.data.password
            "passwordStrength" -> vm.data.passwordStrength
            "isSubmitting" -> vm.data.isSubmitting
            "emailError" -> vm.data.emailError
            "strengthTone" -> vm.data.strengthTone
            "fieldErrorsVisibility" -> vm.data.fieldErrorsVisibility
            "errorMessage" -> vm.data.errorMessage
            "retryVisibility" -> vm.data.retryVisibility
            "loginEmail" -> vm.data.loginEmail
            else -> error("branch-harness: no data field named '$name'")
        }

        override fun setState(state: Map<String, Any?>) {
            for ((name, value) in state) {
                when (name) {
                    "email" -> vm.data.email = value as String
                    "password" -> vm.data.password = value as String
                    "passwordStrength" -> vm.data.passwordStrength = value as String
                    "isSubmitting" -> vm.data.isSubmitting = value as Boolean
                    "emailError" -> vm.data.emailError = value as String
                    "strengthTone" -> vm.data.strengthTone = value as String
                    "fieldErrorsVisibility" -> vm.data.fieldErrorsVisibility = value as String
                    "errorMessage" -> vm.data.errorMessage = value as String
                    "retryVisibility" -> vm.data.retryVisibility = value as String
                    "loginEmail" -> vm.data.loginEmail = value as String
                    else -> error("branch-harness: no data field named '$name'")
                }
            }
        }

        override fun expectTransition(destination: String) {
            val last = navigations.lastOrNull()
            if (last != destination) {
                throw AssertionError("expected transition to '$destination', got '${last ?: "none"}'")
            }
        }

        override fun resolveString(key: String): String = "@" + key
    }
}
