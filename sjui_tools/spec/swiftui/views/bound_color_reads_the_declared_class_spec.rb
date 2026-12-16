# frozen_string_literal: true

require 'json'
require 'swiftui/views/view_converter'
require 'swiftui/view_registry'
require 'swiftui/converter_factory'
require 'swiftui/binding/handlers/label_binding_handler'
require 'swiftui/binding/handlers/button_binding_handler'
require_relative '../../support/emitted_swift'

# A bound colour reads the class the data section declares, in every colour
# slot (ticket sjui-bound-color-class-ignored-for-border-and-view-background).
#
#   class Color         -> data.x ?? <slot fallback>   (data.x with a defaultValue)
#   class String        -> getColor(for: data.x) ?? <slot fallback>
#   not declared        -> getColor(for: data.x) ?? <slot fallback>
#
# The fill of a View with a cornerRadius read the declaration; `borderColor`,
# the `background` stage and a bound `fontColor` (the Label / Button binding
# handlers) did not, and wrapped a `Color` property in `getColor(for:)`. The
# library's `getColor(for identifier: Any)` takes it — the colour comes back —
# but `Color?` coerced to `Any` is a compiler warning per site, one that a
# project cannot clear without editing generated code.
RSpec.describe 'sjui codegen: a bound colour reads the declared class' do
  include EmittedSwift

  before(:all) { SjuiTools::SwiftUI::Views::BaseViewConverter.validation_enabled = false }
  after(:all) { SjuiTools::SwiftUI::Views::BaseViewConverter.validation_enabled = true }
  after { SjuiTools::SwiftUI::Views::ColorHelper.data_definitions = {} }

  BOUND_COLOR_GET = 'SwiftJsonUIConfiguration.shared.getColor(for: '

  def emit(node)
    factory = SjuiTools::SwiftUI::ConverterFactory.new
    factory.create_converter(node, 0, nil, factory).convert.to_s
  end

  def declare(defs)
    SjuiTools::SwiftUI::Views::ColorHelper.data_definitions = defs
  end

  BOUND_COLOR_DECLARATIONS = {
    'Color' => { 'c' => { 'class' => 'Color' } },
    'String' => { 'c' => { 'class' => 'String' } },
    'not declared' => {}
  }.freeze

  # [expected for border, expected for background]
  BOUND_COLOR_EXPECTED = {
    'Color' => ['data.c ?? Color.black', 'data.c ?? Color.clear'],
    'String' => ["#{BOUND_COLOR_GET}data.c) ?? Color.black", "#{BOUND_COLOR_GET}data.c) ?? Color.clear"],
    'not declared' => ["#{BOUND_COLOR_GET}data.c) ?? Color.black", "#{BOUND_COLOR_GET}data.c) ?? Color.clear"]
  }.freeze

  BOUND_COLOR_DECLARATIONS.each do |label, defs|
    border, background = BOUND_COLOR_EXPECTED.fetch(label)

    it "borderColor, class #{label}" do
      declare(defs)
      code = emit('type' => 'View', 'borderWidth' => 2, 'borderColor' => '@{c}',
                  'child' => [{ 'type' => 'Label', 'text' => 'a' }])
      expect(code).to include(".stroke(#{border}, lineWidth: 2)")
    end

    it "background (the background stage), class #{label}" do
      declare(defs)
      code = emit('type' => 'View', 'background' => '@{c}',
                  'child' => [{ 'type' => 'Label', 'text' => 'a' }])
      expect(code).to include(".background(#{background})")
    end

    it "the fill of a View with a cornerRadius, class #{label} (unchanged)" do
      declare(defs)
      code = emit('type' => 'View', 'cornerRadius' => 2, 'background' => '@{c}')
      expect(code).to include(".fill(#{background})")
    end

    it "a bound fontColor through the Label and Button handlers, class #{label}" do
      declare(defs)
      [SjuiTools::SwiftUI::Binding::LabelBindingHandler,
       SjuiTools::SwiftUI::Binding::ButtonBindingHandler].each do |handler|
        out = handler.new.handle_specific_binding({}, 'fontColor', '@{c}')
        expect(out).to eq(".foregroundColor(#{background})"), handler.name
      end
    end
  end

  it 'a Color property with a defaultValue is read as it is, in border and background' do
    declare('c' => { 'class' => 'Color', 'defaultValue' => 'Color.red' })
    code = emit('type' => 'View', 'borderWidth' => 1, 'borderColor' => '@{c}', 'background' => '@{c}',
                'child' => [{ 'type' => 'Label', 'text' => 'a' }])
    expect(code).to include('.stroke(data.c, lineWidth: 1)')
    expect(code).to include('.background(data.c)')
  end

  # The two layout shapes the ticket reports, under neutral names
  # (spec/fixtures/json/bound_color_class_*.json): a View with cornerRadius +
  # borderWidth whose border and fill bind Color properties, and a View with
  # children whose border and background both bind Color properties.
  BOUND_COLOR_FIXTURES = %w[fill_cell chip_cell].to_h do |name|
    [name, JSON.parse(File.read(File.expand_path("../../fixtures/json/bound_color_class_#{name}.json", __dir__)))]
  end.freeze

  def emit_fixture(json)
    defs = json['child'].select { |c| c['data'] }.flat_map { |c| c['data'] }.to_h { |d| [d['name'], d] }
    declare(defs)
    emit(json)
  end

  # What the data model declares for these properties (no defaultValue):
  # a Color class is `Color?`, a String one `String?`.
  BOUND_COLOR_FIXTURE_DATA = ['var dotColor: Color? = nil', 'var fillColor: Color? = nil',
                  'var chipBackgroundColor: Color? = nil', 'var chipBorderColor: Color? = nil',
                  'var chipText: String? = nil'].freeze

  def fixture_view
    compilable_view("VStack {\n#{BOUND_COLOR_FIXTURES.values.map { |j| emit_fixture(j) }.join("\n")}\n}", data: BOUND_COLOR_FIXTURE_DATA)
  end

  it 'the two fixture shapes emit no getColor for a Color property' do
    BOUND_COLOR_FIXTURES.each do |name, json|
      code = emit_fixture(json)
      expect(code).not_to include(BOUND_COLOR_GET), name
    end
    expect(emit_fixture(BOUND_COLOR_FIXTURES['fill_cell'])).to include('.fill(data.fillColor ?? Color.clear)')
      .and include(".stroke(data.dotColor ?? Color.black, lineWidth: 1.5)")
    expect(emit_fixture(BOUND_COLOR_FIXTURES['chip_cell'])).to include('.background(data.chipBackgroundColor ?? Color.clear)')
      .and include('.stroke(data.chipBorderColor ?? Color.black, lineWidth: 1)')
  end

  it 'the two fixture shapes compile' do
    expect(fixture_view).to compile_as_swift
  end

  # The warning itself. The shared compile stub declares `getColor(for hex:
  # String)`; the library's is `getColor(for identifier: Any) -> Color?`
  # (SwiftJsonUIConfiguration.swift), and only that signature makes the
  # `Color?` -> `Any` coercion a warning rather than an error. So this arm
  # type-checks against a configuration declared as the library declares it,
  # and the control shows the check sees the warning when the old spelling
  # is there.
  describe 'against the library-shaped getColor(for: Any)' do
    def library_shaped(fragment)
      <<~SWIFT
        import SwiftUI
        final class SwiftJsonUIConfiguration {
            static let shared = SwiftJsonUIConfiguration()
            func getColor(for identifier: Any) -> Color? { identifier as? Color }
        }
        struct PartialAttributedText: View {
            init(_ text: String, fontColor: Color? = nil, textAlignment: TextAlignment = .leading) {}
            var body: some View { Text("") }
        }
        extension String { func localized() -> String { self } }
        struct TestData {
        #{BOUND_COLOR_FIXTURE_DATA.map { |d| "    #{d}" }.join("\n")}
        }
        struct EmittedHost: View {
            let data = TestData()
            var body: some View {
        #{fragment.lines.map { |l| "        #{l}" }.join}
            }
        }
      SWIFT
    end

    def typecheck(source)
      skip(SwiftCompiler.unavailable_reason) if SwiftCompiler.unavailable_reason
      SwiftCompiler.send(:run_swiftc, source, '-typecheck')
    end

    BOUND_COLOR_COERCED = 'implicitly coerced from'

    it 'the fixture shapes type-check with no warning' do
      fragment = "VStack {\n#{BOUND_COLOR_FIXTURES.values.map { |j| emit_fixture(j) }.join("\n")}\n}"
      run = typecheck(library_shaped(fragment))
      expect(run[:status]).to be_success, run[:output]
      expect(run[:output]).not_to include('warning:'), run[:output]
    end

    it 'control: the old spelling is the warning this check looks for' do
      old = "Rectangle()\n    .stroke(SwiftJsonUIConfiguration.shared.getColor(for: data.dotColor) ?? Color.black, lineWidth: 1)"
      run = typecheck(library_shaped(old))
      expect(run[:status]).to be_success, run[:output]
      expect(run[:output]).to include(BOUND_COLOR_COERCED), run[:output]
    end
  end
end
