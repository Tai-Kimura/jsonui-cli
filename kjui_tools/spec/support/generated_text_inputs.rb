# frozen_string_literal: true

require 'set'
require_relative '../../lib/compose/components/textfield_component'
require_relative '../../lib/compose/components/textview_component'
require_relative '../../lib/compose/helpers/import_manager'

# A whole Kotlin file around the text inputs the generator emits (disabledBackground fixed and bound, a hint with no
# hintColor), for a run on real Compose: KotlinJsonUI's GeneratedTextInputsTest reads its pixels. The committed file is
# spec/fixtures/kotlin/GeneratedTextInputs.kt; KotlinJsonUI holds the same file, byte for byte. Rewrite it with
#   ruby kjui_tools/spec/support/generated_text_inputs.rb
module GeneratedTextInputs
  PATH = File.expand_path('../fixtures/kotlin/GeneratedTextInputs.kt', __dir__)
  COMPONENTS = {
    'TextField' => KjuiTools::Compose::Components::TextFieldComponent,
    'TextView' => KjuiTools::Compose::Components::TextViewComponent
  }.freeze
  COLOURS = { 'background' => '#0000FF', 'disabledBackground' => '#999999' }.freeze
  CASES = {
    'literal' => COLOURS.merge('enabled' => false),
    'bound' => COLOURS.merge('enabled' => '@{on}'),
    'boundColour' => COLOURS.merge('disabledBackground' => '@{disabledColour}', 'enabled' => '@{on}'),
    'undeclared' => { 'background' => '#0000FF', 'enabled' => '@{on}' },
    'hint' => { 'hint' => 'HHHH', 'hintFontSize' => 32, 'enabled' => '@{on}' }
  }.freeze
  OWN_IMPORTS = %w[
    androidx.compose.foundation.layout.requiredHeight androidx.compose.foundation.layout.requiredWidth
    androidx.compose.material3.Text
    androidx.compose.runtime.Composable androidx.compose.ui.Modifier androidx.compose.ui.graphics.Color
    androidx.compose.ui.unit.dp androidx.compose.ui.unit.sp
  ].freeze

  module_function

  def emit
    resolver = KjuiTools::Compose::Helpers::ResourceResolver
    before = resolver.data_definitions
    resolver.data_definitions = {
      'on' => { 'name' => 'on', 'class' => 'Boolean' }, 'disabledColour' => { 'name' => 'disabledColour', 'class' => 'Color' }
    }
    required = Set.new
    branches = COMPONENTS.flat_map do |type, component|
      CASES.map do |name, attributes|
        node = { 'type' => type, 'width' => 200, 'height' => 100 }.merge(attributes)
        "        \"#{type}.#{name}\" -> {\n#{component.generate(node, 3, required, nil).chomp}\n        }\n"
      end
    end
    [branches.join, required]
  ensure
    resolver.data_definitions = before
  end

  def source
    body, required = emit
    map = KjuiTools::Compose::Helpers::ImportManager.get_imports_map
    imports = required.reject { |key| key.is_a?(String) }.flat_map { |key| Array(map.fetch(key)) }
    imports = (imports + OWN_IMPORTS.map { |name| "import #{name}" }).uniq.sort
    <<~KOTLIN
      // Written by jsonui-cli kjui_tools/spec/support/generated_text_inputs.rb: the inputs are the generator's own output.
      // Do not edit; rewrite it there and copy it.
      package com.kotlinjsonui.generated

      #{imports.join("\n")}

      class GeneratedTextInputsData(val on: Boolean?, val disabledColour: Color?)

      @Composable
      fun GeneratedTextInputs(case: String, data: GeneratedTextInputsData) {
          when (case) {
    KOTLIN
      .then { |head| "#{head}#{body}    }\n}\n" }
  end
end

File.write(GeneratedTextInputs::PATH, GeneratedTextInputs.source) if $PROGRAM_NAME == __FILE__
