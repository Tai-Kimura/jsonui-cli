// Written by jsonui-cli kjui_tools/spec/support/generated_pager.rb: the pager is the generator's own output.
// Do not edit; rewrite it there and copy it.
package com.kotlinjsonui.generated

import androidx.compose.foundation.gestures.stopScroll
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.requiredHeight
import androidx.compose.foundation.layout.requiredWidth
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.foundation.text.BasicText
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.testTagsAsResourceId
import androidx.compose.ui.unit.dp
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewmodel.compose.viewModel
import com.kotlinjsonui.components.LocalCollectionScrollMemory
import com.kotlinjsonui.data.CollectionDataSource
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.drop
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch

class GeneratedPagerData(val currentPage: Int, val items: CollectionDataSource?, val target: Any?, val onPage: ((Int) -> Unit)?)

class GeneratedPagerViewModel(private val write: (Map<String, Any>) -> Unit) {
    fun updateData(updates: Map<String, Any>) = write(updates)
}

class PageCellViewModel : ViewModel() {
    var title by mutableStateOf("")
    fun updateData(updates: Map<String, Any>) { title = updates["title"] as String }
}

@Composable
fun PageCellView(viewModel: PageCellViewModel, modifier: Modifier = Modifier) {
    Box(modifier, contentAlignment = Alignment.Center) { BasicText(viewModel.title) }
}

@Composable
fun GeneratedPager(data: GeneratedPagerData, viewModel: GeneratedPagerViewModel) {
    val pageCount = data.items?.sections?.firstOrNull()?.cells?.data?.size ?: 0
    val pagerState = rememberPagerState(initialPage = (data.currentPage).coerceIn(0, (pageCount - 1).coerceAtLeast(0))) { pageCount }
    var programmaticScroll by remember { mutableStateOf<String?>(null) }
    val pageChangeHandler by rememberUpdatedState(data.onPage)
    var pageTold by remember { mutableStateOf(pagerState.currentPage) }
    val pageAsked = remember { arrayOfNulls<Int>(1) }
    LaunchedEffect(data.currentPage, pageCount) {
        val askedBefore = pageAsked[0]
        pageAsked[0] = if (pageCount == 0) null else data.currentPage
        if (pageCount == 0) {
            if (programmaticScroll == "currentPage") programmaticScroll = null
            return@LaunchedEffect
        }
        if (askedBefore == data.currentPage && programmaticScroll == "scrollTo") return@LaunchedEffect
        val target = data.currentPage.coerceIn(0, pageCount - 1)
        var byFinger = false
        if (pagerState.currentPage != target || programmaticScroll != null || (askedBefore == null && pagerState.currentPageOffsetFraction != 0f)) {
            programmaticScroll = "currentPage"
            try {
                pagerState.stopScroll()
                pagerState.animateScrollToPage(target)
            } catch (e: CancellationException) {
                // Replaced by the next scroll, which takes the flag; else a finger has the pager: wait until it rests.
                currentCoroutineContext().ensureActive()
                do {
                    if (programmaticScroll != "currentPage") return@LaunchedEffect
                    snapshotFlow { pagerState.isScrollInProgress }.first { !it }
                    withFrameNanos { }
                } while (pagerState.isScrollInProgress)
                byFinger = true
            }
            if (programmaticScroll != "currentPage") return@LaunchedEffect
            programmaticScroll = null
        }
        val offBound = byFinger && data.currentPage != pagerState.currentPage
        if (data.currentPage != pagerState.currentPage) viewModel.updateData(mapOf("currentPage" to pagerState.currentPage))
        if (pagerState.currentPage != pageTold || offBound) {
            pageTold = pagerState.currentPage
            pageChangeHandler?.invoke(pagerState.currentPage)
        }
    }
    val scrollToMemory = LocalCollectionScrollMemory.current
    val scrollToArmed = remember { mutableStateOf(scrollToMemory?.isRequestOnEntry("pager", data.target) == true) }
    val scrollToScope = rememberCoroutineScope()
    val scrollToLanding = remember { arrayOfNulls<kotlinx.coroutines.Job>(1) }
    val scrollToDebug = (androidx.compose.ui.platform.LocalContext.current.applicationInfo.flags and android.content.pm.ApplicationInfo.FLAG_DEBUGGABLE) != 0
    LaunchedEffect(data.target) {
        scrollToMemory?.record("pager", data.target)
        // A change scrolls; the value the Collection first composes with does not (jsonui-cli 1.9.0).
        if (!scrollToArmed.value) { scrollToArmed.value = true; return@LaunchedEffect }
        val raw = data.target?.toString().orEmpty()
        if (raw.isEmpty()) return@LaunchedEffect
        val scrollValue: Any? = data.target
        val cell = if (scrollValue is Number) scrollValue.toInt() else listOf(data.items?.sections.orEmpty().getOrNull(0)?.cells?.data.orEmpty()).flatten().indexOfFirst { (it["cellId"] as? String) == raw }
        val legacyIndex = if (scrollValue !is Number && cell < 0) raw.substringBefore("#").takeIf { it.isNotEmpty() && it.all(Char::isDigit) }?.toIntOrNull() else null
        if (cell < 0 && legacyIndex == null) return@LaunchedEffect
        if (legacyIndex != null && scrollToDebug) android.util.Log.w("Collection", "Collection pager: scrollTo \"$raw\" is no cell's key — read as the legacy lazy item index $legacyIndex. " +
            "Scroll by a cell's key, or by its index among the cells (jsonui-cli 1.9.0, Collection.scrollTo).")
        if (legacyIndex == null && cell >= listOf(data.items?.sections.orEmpty().getOrNull(0)?.cells?.data.orEmpty()).sumOf { it.size }) return@LaunchedEffect
        val index = legacyIndex ?: (cell)
        if (index !in 0 until pageCount) return@LaunchedEffect
        scrollToLanding[0]?.cancel()
        scrollToLanding[0] = scrollToScope.launch {
            var byFinger = false
            programmaticScroll = "scrollTo"
            try {
                pagerState.stopScroll()
                pagerState.animateScrollToPage(index)
            } catch (e: CancellationException) {
                // Replaced by the next scroll, which takes the flag; else a finger has the pager: wait until it rests.
                currentCoroutineContext().ensureActive()
                do {
                    if (programmaticScroll != "scrollTo") return@launch
                    snapshotFlow { pagerState.isScrollInProgress }.first { !it }
                    withFrameNanos { }
                } while (pagerState.isScrollInProgress)
                byFinger = true
            }
            if (programmaticScroll != "scrollTo") return@launch
            programmaticScroll = null
            val offBound = byFinger && data.currentPage != pagerState.currentPage
            if (data.currentPage != pagerState.currentPage) viewModel.updateData(mapOf("currentPage" to pagerState.currentPage))
            if (pagerState.currentPage != pageTold || offBound) {
                pageTold = pagerState.currentPage
                pageChangeHandler?.invoke(pagerState.currentPage)
            }
        }
    }
    LaunchedEffect(pagerState) {
        snapshotFlow { pagerState.currentPage }.drop(1).collect { page ->
            if (programmaticScroll == null) {
                viewModel.updateData(mapOf("currentPage" to page))
                if (page != pageTold) {
                    pageTold = page
                    pageChangeHandler?.invoke(page)
                }
            }
        }
    }
    HorizontalPager(
        state = pagerState,
        modifier = Modifier
            .requiredWidth(300.dp)
            .requiredHeight(120.dp)
            .testTag("pager")
            .semantics { testTagsAsResourceId = true }
    ) { page ->
        val cellData = data.items?.sections?.firstOrNull()?.cells
        if (cellData != null) {
            val item = cellData.data.getOrNull(page)
            if (item != null) {
                val cellViewModel: PageCellViewModel = viewModel(key = "PageCell_page_${page}_${viewModel.hashCode()}")
                remember(cellViewModel, item) { cellViewModel.updateData(item); item }
                LaunchedEffect(item) {
                    cellViewModel.updateData(item)
                }
                PageCellView(
                    viewModel = cellViewModel,
                    modifier = Modifier.testTag("pager_item_$page").fillMaxSize()
                )
            }
        }
    }
}
