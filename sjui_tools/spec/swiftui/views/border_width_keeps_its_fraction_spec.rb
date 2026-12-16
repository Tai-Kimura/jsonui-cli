# frozen_string_literal: true

require 'swiftui/views/view_converter'
require 'swiftui/views/button_converter'
require 'swiftui/view_registry'
require 'swiftui/converter_factory'
require_relative '../../support/emitted_swift'

# A literal borderWidth keeps its fraction (ticket
# sjui-border-width-fraction-truncated). `1.5` was written `lineWidth: 1` on a
# View's border and `borderWidth: 1` on a Button — `.to_i` — while the Dynamic
# runtime, Compose (`1.5.dp`) and the web (`1.5px`) draw 1.5. A whole number
# (1, 1.0, "1") is written 1, as before, so a layout without a fraction
# generates the same text; a bound width is the expression it was.
RSpec.describe 'sjui codegen: borderWidth keeps its fraction' do
  include EmittedSwift

  before(:all) { SjuiTools::SwiftUI::Views::BaseViewConverter.validation_enabled = false }
  after(:all) { SjuiTools::SwiftUI::Views::BaseViewConverter.validation_enabled = true }

  def emit(node)
    factory = SjuiTools::SwiftUI::ConverterFactory.new
    factory.create_converter(node, 0, nil, factory).convert.to_s
  end

  def view_with(width)
    { 'type' => 'View', 'borderWidth' => width, 'borderColor' => '#000000',
      'child' => [{ 'type' => 'Label', 'text' => 'a' }] }
  end

  BORDER_WIDTH_LITERALS = {
    1.5 => '1.5', '1.5' => '1.5', 0.5 => '0.5',
    1 => '1', 1.0 => '1', '1' => '1', '2.0' => '2'
  }.freeze

  BORDER_WIDTH_LITERALS.each do |width, written|
    it "View #{width.inspect} -> lineWidth: #{written}" do
      expect(emit(view_with(width))).to include("lineWidth: #{written})")
    end

    it "Button #{width.inspect} -> borderWidth: #{written}" do
      code = emit('type' => 'Button', 'text' => 'a', 'borderWidth' => width, 'borderColor' => '#000000')
      expect(code).to include("borderWidth: #{written},")
    end
  end

  it 'a bound width is the expression it was, on a View and a Button' do
    expect(emit(view_with('@{w}'))).to include('lineWidth: CGFloat(data.w')
    expect(emit('type' => 'Button', 'text' => 'a', 'borderWidth' => '@{w}', 'borderColor' => '#000000'))
      .to include('borderWidth: CGFloat(data.w')
  end

  it 'the View widths compile' do
    codes = [1.5, 1, 1.0, '1.5', '@{w}'].map { |w| emit(view_with(w)) }
    expect(compilable_view("VStack {\n#{codes.join("\n")}\n}", data: ['var w: Double? = nil']))
      .to compile_as_swift
  end
end
