// Branch-contract test harness for `feed` — CONSUMER-OWNED.
package com.example.branchtests

import com.example.latefeed.FeedData
import com.example.latefeed.FeedRepository
import com.example.latefeed.FeedViewModel
import kotlinx.coroutines.test.TestDispatcher

fun createFeedBranchHarness(baseUrl: String, dispatcher: TestDispatcher): BranchHarness {
    // server.url("/") ends with "/"; the repository adds "/feed".
    val vm = FeedViewModel(FeedData(status = "", offline = false, loading = false), FeedRepository(baseUrl.removeSuffix("/")))
    return object : BaseBranchHarness(vm, dispatcher) {
        override fun readField(name: String): Any? = when (name) {
            "status" -> vm.data.status
            "offline" -> vm.data.offline
            "loading" -> vm.data.loading
            else -> error("branch-harness: no data field named '$name'")
        }

        override fun setState(state: Map<String, Any?>) {
            for ((name, value) in state) {
                when (name) {
                    "status" -> vm.data.status = value as String
                    "offline" -> vm.data.offline = value as Boolean
                    "loading" -> vm.data.loading = value as Boolean
                    else -> error("branch-harness: no data field named '$name'")
                }
            }
        }

        override fun expectTransition(destination: String) {
            throw AssertionError("expected transition to '$destination', got 'none'")
        }

        override fun resolveString(key: String): String = "@" + key
    }
}
