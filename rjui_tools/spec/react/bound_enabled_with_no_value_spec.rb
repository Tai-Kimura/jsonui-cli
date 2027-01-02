# frozen_string_literal: true

require_relative '../spec_helper'
require 'json'
require 'open3'
Dir[File.expand_path('../../lib/react/converters/*_converter.rb', __dir__)].sort.each { |file| require file }

# A bound `enabled` is read one way on every part (jsonui-cli ticket ios-android-disabledbackground-four-older-
# differences): no value is disabled, a `!` is applied after that, and a `??` default is the value's — as the generated
# iOS and Android code reads it. `!data.on ?? true` is `(!data.on) ?? true`, so the default was never read: a control
# whose value was not there was disabled while its layout said true. Every gate the part emits is evaluated.
RSpec.describe 'rjui bound enabled with no value' do
  conv = RjuiTools::React::Converters
  parts = {
    'View' => [conv::ViewConverter, {}], 'Label' => [conv::LabelConverter, { 'text' => 'a', 'disabledFontColor' => '#555555' }],
    'Button' => [conv::ButtonConverter, { 'text' => 'a' }], 'TextField' => [conv::TextFieldConverter, {}], 'TextView' => [conv::TextViewConverter, {}],
    'SelectBox' => [conv::SelectBoxConverter, { 'items' => ['a'] }], 'Switch' => [conv::SwitchConverter, {}], 'Toggle' => [conv::ToggleConverter, {}],
    'Radio' => [conv::RadioConverter, { 'items' => ['a'] }], 'Segment' => [conv::SegmentConverter, { 'items' => ['a'] }], 'Slider' => [conv::SliderConverter, {}],
    'TabView' => [conv::TabViewConverter, { 'tabs' => [{ 'title' => 'a', 'view' => 'x' }] }]
  }
  # `enabled` as written => is it enabled with no value, true, false
  forms = {
    '@{on}' => [false, true, false], '@{!on}' => [true, false, true], '@{on ?? true}' => [true, true, false],
    '@{on ?? false}' => [false, true, false], '@{!on ?? true}' => [false, false, true]
  }

  def evaluate(expressions)
    script = "const out = #{expressions.to_json}.map((e) => [undefined, true, false].map((on) => !new Function('data', 'return (' + e + ')')({ on })));" \
             'console.log(JSON.stringify(out))'
    out, status = Open3.capture2e('node', '-e', script)
    raise out unless status.success?

    JSON.parse(out)
  end

  parts.each do |name, (converter, extra)|
    it "#{name}: every gate reads the value the same way", :aggregate_failures do
      forms.each do |written, expected|
        jsx = converter.new({ 'type' => name, 'id' => 'q', 'enabled' => written }.merge(extra), {}).convert(0).to_s
        gates = jsx.scan(/disabled=\{([^}]*data\.on[^}]*)\}/).flatten + jsx.scan(/\$\{(!?[^?{}]*data\.on(?: \?\? \w+)?\)*) \? '[^']*(?:cursor-not-allowed|pointer-events-none)/).flatten
        expect(gates).not_to be_empty, "#{name} #{written}: no gate in #{jsx}"
        evaluate(gates).each_with_index { |enabled, i| expect(enabled).to eq(expected), "#{name} #{written}: #{gates[i]} is enabled=#{enabled}" }
      end
    end
  end
end
