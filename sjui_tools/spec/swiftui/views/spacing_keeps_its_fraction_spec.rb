# frozen_string_literal: true

require 'json'

require 'swiftui/views/view_converter'
require 'swiftui/views/label_converter'
require 'swiftui/views/textfield_converter'
require 'swiftui/views/button_converter'
require 'swiftui/view_registry'
require 'swiftui/converter_factory'
require_relative '../../support/emitted_swift'

# A written number keeps its fraction in the spacing and radius slots (ticket
# sjui-padding-value-truncates-fractions). padding_value, margin_value and the
# other spellings that wrote `.to_i` drew 1.5 as 1, while the Dynamic runtime,
# Compose and the web keep 1.5. A whole number (1, 1.0) is written as an
# integer, as before, so a layout without a fraction generates the same text.
RSpec.describe 'sjui codegen: spacing and radius keep their fraction' do
  include EmittedSwift

  before(:all) { SjuiTools::SwiftUI::Views::BaseViewConverter.validation_enabled = false }
  after(:all) { SjuiTools::SwiftUI::Views::BaseViewConverter.validation_enabled = true }

  def emit(node)
    factory = SjuiTools::SwiftUI::ConverterFactory.new
    factory.create_converter(node, 0, nil, factory).convert.to_s
  end

  def self.spacing_view(attrs)
    { 'type' => 'View', 'child' => [{ 'type' => 'Label', 'text' => 'a' }] }.merge(attrs)
  end

  def view(attrs) = self.class.spacing_view(attrs)

  # [attributes, a line the 1.5 spelling writes, the same line for 1.0]
  SPACING_FRACTION_CASES = {
    'paddings scalar' => [spacing_view('paddings' => 1.5), '.padding(1.5)', '.padding(1)'],
    'paddings [v, h]' => [spacing_view('paddings' => [1.5, 2.5]), '.padding(.horizontal, 2.5)', nil],
    'paddingTop' => [spacing_view('paddingTop' => 1.5), '.padding(.top, 1.5)', '.padding(.top, 1)'],
    'margins scalar' => [spacing_view('margins' => 1.5), '.padding(.all, 1.5)', '.padding(.all, 1)'],
    'cornerRadius on a View' => [spacing_view('cornerRadius' => 1.5, 'background' => '#FF0000'), '.cornerRadius(1.5)', '.cornerRadius(1)'],
    'insetHorizontal' => [spacing_view('insetHorizontal' => 1.5), '.padding(.horizontal, 1.5)', '.padding(.horizontal, 1)'],
    'Label cornerRadius' => [{ 'type' => 'Label', 'text' => 'a', 'cornerRadius' => 1.5 }, '.cornerRadius(1.5)', '.cornerRadius(1)'],
    'Label edgeInset' => [{ 'type' => 'Label', 'text' => 'a', 'edgeInset' => 1.5 }, '.padding(1.5)', '.padding(1)'],
    "Label edgeInset '1.5|2'" => [{ 'type' => 'Label', 'text' => 'a', 'edgeInset' => '1.5|2' }, '1.5', nil],
    'TextField cornerRadius' => [{ 'type' => 'TextField', 'hint' => 'a', 'cornerRadius' => 1.5 }, '.cornerRadius(1.5)', '.cornerRadius(1)'],
    'Button cornerRadius' => [{ 'type' => 'Button', 'text' => 'a', 'cornerRadius' => 1.5 }, 'cornerRadius: 1.5,', 'cornerRadius: 1,'],
    'Button fontSize' => [{ 'type' => 'Button', 'text' => 'a', 'fontSize' => 13.5 }, 'fontSize: 13.5,', nil]
  }.freeze

  def with_whole(node)
    JSON.parse(JSON.generate(node).gsub(/(?<![\d.])1\.5(?![\d])/, '1.0'))
  end

  SPACING_FRACTION_CASES.each do |label, (node, fraction, whole)|
    it "#{label}: 1.5 is written 1.5" do
      expect(emit(node)).to include(fraction)
    end

    next unless whole

    it "#{label}: 1.0 is written as it always was" do
      expect(emit(with_whole(node))).to include(whole)
    end
  end

  it 'a margin on one edge keeps its fraction' do
    code = emit({ 'type' => 'View', 'orientation' => 'vertical',
                  'child' => [{ 'type' => 'Label', 'text' => 'a', 'topMargin' => 1.5 }] })
    expect(code).to include('1.5')
    expect(code).not_to match(/\.padding\(\.top, 1\)/)
  end

  it 'a bound padding is the expression it was' do
    expect(emit(view('paddingTop' => '@{p}'))).to include('.padding(.top, CGFloat(data.p')
  end

  # A decimal string is drawn as its number since 2.6.18 (ticket
  # jui-string-number-attributes-read-as-numbers; decimal_string_reads_as_number_spec).
  it 'a decimal string is drawn as its number' do
    expect(emit(view('paddingTop' => '1.5'))).to include('.padding(.top, 1.5)')
  end

  it 'the View cases compile' do
    nodes = SPACING_FRACTION_CASES.values.map(&:first).select { |n| n['type'] == 'View' }
    codes = nodes.map { |n| emit(n) }
    expect(compilable_view("VStack {\n#{codes.join("\n")}\n}")).to compile_as_swift
  end
end
