# frozen_string_literal: true

require 'swiftui/views/base_view_converter'
require 'swiftui/converter_factory'
require_relative '../../support/emitted_swift'

# A bound `enabled` is read one way on every part (jsonui-cli ticket ios-android-disabledbackground-four-older-
# differences): a Bool the data declares with no default is an optional, and no value is disabled — `(data.on ?? false)`,
# a `!` after it. Button and the text field wrote the optional bare, which does not compile; so did CheckBox, which
# also dropped the `!`. The operated arm is AbsentEnabledProbeUITests in SwiftJsonUI's ConformanceHost.
RSpec.describe 'sjui bound enabled with no value' do
  include EmittedSwift

  before(:all) { SjuiTools::SwiftUI::Views::BaseViewConverter.validation_enabled = false }
  after(:all) { SjuiTools::SwiftUI::Views::BaseViewConverter.validation_enabled = true }

  PARTS = {
    'View' => {}, 'Label' => { 'text' => 'a' }, 'Button' => { 'text' => 'a' }, 'TextField' => {}, 'TextView' => {},
    'TextField secure' => { 'input' => 'password' }, 'SelectBox' => { 'items' => ['a'] }, 'Switch' => {}, 'Toggle' => {},
    'CheckBox' => {}, 'Radio' => { 'items' => ['a'] }, 'Segment' => { 'items' => ['a'] }, 'Slider' => {},
    'TabView' => { 'tabs' => [{ 'title' => 'a', 'view' => 'x' }] }
  }.freeze

  def reads(part, enabled)
    factory = SjuiTools::SwiftUI::ConverterFactory.new
    node = { 'type' => part.split.first, 'id' => 'q', 'enabled' => enabled }.merge(PARTS.fetch(part))
    factory.create_converter(node, 0, nil, factory).convert.to_s.scan(/([!(]*)(data\.on\b(?: \?\? \w+)?)/)
  end

  PARTS.each_key do |part|
    it "#{part}: every read has its fallback, and the same sign" do
      plain = reads(part, '@{on}')
      negated = reads(part, '@{!on}')
      expect(plain).not_to be_empty
      expect((plain + negated).map(&:last).uniq).to eq(['data.on ?? false'])
      expect(negated.map { |sign, _| sign.count('!') }).to eq(plain.map { |sign, _| sign.count('!') + 1 })
    end
  end

  it 'the negation of a negation is in parentheses (`!!x` is not Swift)' do
    factory = SjuiTools::SwiftUI::ConverterFactory.new
    code = factory.create_converter({ 'type' => 'TextField', 'id' => 'q', 'enabled' => '@{!on}' }, 0, nil, factory).convert.to_s
    expect(code).to include('.disabled(!(!(data.on ?? false)))')
    expect(code).not_to include('!!')
  end

  it 'a Bool the data declares as one is read bare, as before' do
    allow(SjuiTools::SwiftUI::Binding::BindingExpression).to receive(:non_optional?).and_return(true)
    { 'Button' => 'isEnabled: data.on', 'TextField' => '.disabled(!data.on)', 'CheckBox' => 'isEnabled: data.on,' }.each do |part, line|
      factory = SjuiTools::SwiftUI::ConverterFactory.new
      expect(factory.create_converter({ 'type' => part, 'id' => 'q', 'enabled' => '@{on}' }, 0, nil, factory).convert.to_s).to include(line)
    end
  end

  # ⚠️ Against stubs of the two library views; the ConformanceHost builds the emission against the library itself.
  it 'compiles with a Bool the data declares with no default', :swift_compile do
    stubs = <<~SWIFT
      struct StateAwareButtonView: View {
          init(text: String, action: @escaping () -> Void, isEnabled: Bool = true) {}
          var body: some View { EmptyView() }
      }
      struct CheckBoxView: View {
          init(isOn: SwiftUI.Binding<Bool>, isEnabled: Bool = true) {}
          var body: some View { EmptyView() }
      }
    SWIFT
    [['Button', { 'text' => 'a' }], ['TextField', {}], ['CheckBox', { 'isOn' => '@{checked}' }]].each do |type, extra|
      %w[@{on} @{!on}].each do |enabled|
        factory = SjuiTools::SwiftUI::ConverterFactory.new
        converter = factory.create_converter({ 'type' => type, 'enabled' => enabled }.merge(extra), 0, nil, factory)
        code = converter.convert.to_s
        # The field's own text state, as the generated file declares it beside `data`.
        source = compilable_view(code, data: ['var on: Bool? = nil', 'var checked: Bool = false'], stubs: stubs)
                 .sub('    let data = TestData()') { |line| ["    @State var data = TestData()", *converter.state_variables.map { |v| "    #{v}" }].join("\n") }
        expect(source).to compile_as_swift, "#{type} #{enabled}:\n#{code}"
      end
    end
  end
end
