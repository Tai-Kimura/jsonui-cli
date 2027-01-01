# frozen_string_literal: true

require 'set'
require_relative '../../lib/compose/components/collection_component'
require_relative '../../lib/compose/helpers/import_manager'

# A whole Kotlin file around the pager the generator emits (bound currentPage, page-change handler, scrollTo), for a run
# on real Compose: KotlinJsonUI's PagerInterruptedScrollTest drives it, next to Dynamic's pager. The committed file is
# spec/fixtures/kotlin/GeneratedPager.kt; KotlinJsonUI holds the same file, byte for byte. Rewrite it with
#   ruby kjui_tools/spec/support/generated_pager.rb
module GeneratedPager
  PATH = File.expand_path('../fixtures/kotlin/GeneratedPager.kt', __dir__)
  NODE = {
    'type' => 'Collection', 'id' => 'pager', 'layout' => 'horizontal', 'paging' => true, 'width' => 300, 'height' => 120,
    'items' => '@{items}', 'currentPage' => '@{currentPage}', 'onValueChange' => '@{onPage}', 'scrollTo' => '@{target}',
    'sections' => [{ 'cell' => 'PageCell' }]
  }.freeze
  OWN_IMPORTS = [
    'androidx.compose.foundation.layout.Box', 'androidx.compose.foundation.layout.fillMaxSize',
    'androidx.compose.foundation.layout.requiredHeight', 'androidx.compose.foundation.layout.requiredWidth',
    'androidx.compose.foundation.text.BasicText', 'androidx.compose.runtime.Composable', 'androidx.compose.ui.Alignment',
    'androidx.compose.ui.Modifier', 'androidx.compose.ui.unit.dp', 'androidx.lifecycle.ViewModel',
    'androidx.lifecycle.viewmodel.compose.viewModel', 'com.kotlinjsonui.data.CollectionDataSource'
  ].freeze

  module_function

  def emit
    resolver = KjuiTools::Compose::Helpers::ResourceResolver
    before = resolver.data_definitions
    resolver.data_definitions = { 'onPage' => { 'name' => 'onPage', 'class' => '((Int) -> Unit)?' } }
    required = Set.new
    body = KjuiTools::Compose::Components::CollectionComponent.generate(NODE, 1, required, nil)
    [body, required]
  ensure
    resolver.data_definitions = before
  end

  def source
    body, required = emit
    map = KjuiTools::Compose::Helpers::ImportManager.get_imports_map
    imports = required.reject { |key| key.is_a?(String) }.flat_map { |key| Array(map.fetch(key)) }
    imports = (imports + OWN_IMPORTS.map { |name| "import #{name}" }).uniq.sort
    <<~KOTLIN
      // Written by jsonui-cli kjui_tools/spec/support/generated_pager.rb: the pager is the generator's own output.
      // Do not edit; rewrite it there and copy it.
      package com.kotlinjsonui.generated

      #{imports.join("\n")}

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
    KOTLIN
      .then { |head| "#{head}#{body.chomp}\n}\n" }
  end
end

File.write(GeneratedPager::PATH, GeneratedPager.source) if $PROGRAM_NAME == __FILE__
