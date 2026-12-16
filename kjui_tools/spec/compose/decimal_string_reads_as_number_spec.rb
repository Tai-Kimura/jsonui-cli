# frozen_string_literal: true

require 'compose/compose_builder'
require 'json'
require_relative '../support/kotlin_compiler'
require_relative '../support/compose_stub_universe'

# A decimal string on a number-typed attribute is drawn as the number it spells
# (ticket jui-string-number-attributes-read-as-numbers): ComposeBuilder reads
# it at the dispatch, next to the `bind` fold (fold_bind), so every component
# draws "1.5" as it draws 1.5.
RSpec.describe 'kjui codegen: a decimal string is drawn as its number' do
  before do
    allow(KjuiTools::Core::ConfigManager).to receive(:load_config).and_return({})
    KjuiTools::Compose::Helpers::ResourceResolver.data_definitions = {}
  end

  emit = lambda do |node|
    builder = KjuiTools::Compose::ComposeBuilder.new
    builder.instance_variable_set(:@responsive_counter, 0)
    builder.instance_variable_set(:@responsive_functions, [])
    # the per-run counters (resolved_textN) are not part of what is drawn
    builder.send(:generate_component, JSON.parse(JSON.generate(node)), 0).to_s.gsub(/(resolved_[a-z]+)\d+/, '\1')
  end

  view = ->(attrs) { { 'type' => 'View', 'child' => [{ 'type' => 'Label', 'text' => 'a' }] }.merge(attrs) }

  cases = {
    'paddings scalar' => view.call('paddings' => 1.5),
    'paddings [v, h]' => view.call('paddings' => [1.5, 2]),
    'paddingTop' => view.call('paddingTop' => 1.5),
    'margins scalar' => view.call('margins' => 1.5),
    'cornerRadius' => view.call('cornerRadius' => 2.5, 'background' => '#FF0000'),
    'width and height' => view.call('width' => 120, 'height' => 40.5),
    'weight' => { 'type' => 'View', 'orientation' => 'horizontal',
                  'child' => [{ 'type' => 'View', 'weight' => 2, 'width' => 0 }] },
    'Label fontSize' => { 'type' => 'Label', 'text' => 'a', 'fontSize' => 13.5 },
    'Button cornerRadius' => { 'type' => 'Button', 'text' => 'a', 'cornerRadius' => 1.5 }
  }

  stringify = lambda do |node|
    node.to_h do |key, value|
      next [key, value.map { |c| stringify.call(c) }] if key == 'child'
      next [key, value] if %w[type text background orientation].include?(key)

      [key, value.is_a?(Array) ? value.map(&:to_s) : (value.is_a?(Numeric) ? value.to_s : value)]
    end
  end

  cases.each do |label, node|
    it "#{label}: the string spelling generates the number's code" do
      expect(emit.call(stringify.call(node))).to eq(emit.call(node))
    end
  end

  it 'draws the cases, written as strings, as Kotlin that compiles' do
    code = cases.values.map { |node| emit.call(stringify.call(node)) }.join("\n")
    expect(<<~KOTLIN).to compile_as_kotlin
      #{ComposeStubUniverse.common_stages(code)}
      fun screen() {
      #{code}
      }
    KOTLIN
  end

  it 'leaves fontWeight "600" as a name (stringIsLiteral) and a binding as a binding' do
    expect(emit.call({ 'type' => 'Label', 'text' => 'a', 'fontWeight' => '600' })).to include('FontWeight.SemiBold')
    expect(emit.call({ 'type' => 'Label', 'text' => 'a', 'fontSize' => '@{size}' })).to include('size')
  end
end
