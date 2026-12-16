# frozen_string_literal: true

require 'json'

require 'swiftui/views/view_converter'
require 'swiftui/views/label_converter'
require 'swiftui/views/textfield_converter'
require 'swiftui/views/button_converter'
require 'swiftui/view_registry'
require 'swiftui/converter_factory'
require_relative '../../support/emitted_swift'

# A decimal string on a number-typed attribute is drawn as the number it spells
# (ticket jui-string-number-attributes-read-as-numbers): the converter factory
# reads it at component dispatch, next to the `bind` fold, so every converter
# draws "1.5" as it draws 1.5 — padding_value no longer sees a string to `to_i`.
RSpec.describe 'sjui codegen: a decimal string is drawn as its number' do
  before(:all) { SjuiTools::SwiftUI::Views::BaseViewConverter.validation_enabled = false }
  after(:all) { SjuiTools::SwiftUI::Views::BaseViewConverter.validation_enabled = true }

  def emit(node)
    factory = SjuiTools::SwiftUI::ConverterFactory.new
    factory.create_converter(node, 0, nil, factory).convert.to_s
  end

  def self.view(attrs)
    { 'type' => 'View', 'child' => [{ 'type' => 'Label', 'text' => 'a' }] }.merge(attrs)
  end

  # Only attributes whose declaration has `number` in its type: Label edgeInset is
  # declared [array, string] (its "8|16" spelling) and insetHorizontal on
  # Collection only, so neither is read here.
  cases = {
    'paddings scalar' => view('paddings' => 1.5),
    'paddings [v, h]' => view('paddings' => [1.5, 2]),
    'paddingTop' => view('paddingTop' => 1.5),
    'margins scalar' => view('margins' => 1.5),
    'cornerRadius on a View' => view('cornerRadius' => 2.5, 'background' => '#FF0000'),
    'width and height' => view('width' => 120, 'height' => 40.5),
    'weight' => view('weight' => 2, 'width' => 0),
    'Label fontSize and cornerRadius' => { 'type' => 'Label', 'text' => 'a', 'fontSize' => 13.5, 'cornerRadius' => 1.5 },
    'TextField cornerRadius' => { 'type' => 'TextField', 'hint' => 'a', 'cornerRadius' => 1.5 },
    'Button cornerRadius and fontSize' => { 'type' => 'Button', 'text' => 'a', 'cornerRadius' => 1.5, 'fontSize' => 13.5 }
  }

  # The same node with every number of the attributes above written as a string.
  define_method(:cases) { cases }

  def as_strings(node)
    node.to_h do |key, value|
      next [key, value] if %w[type child text hint background].include?(key)

      [key, value.is_a?(Array) ? value.map(&:to_s) : (value.is_a?(Numeric) ? value.to_s : value)]
    end
  end

  cases.each do |label, node|
    it "#{label}: the string spelling generates the number's text" do
      expect(emit(as_strings(node))).to eq(emit(node))
    end
  end

  it 'draws the View cases, written as strings, as Swift that compiles' do
    codes = cases.values.select { |n| n['type'] == 'View' }.map { |n| emit(as_strings(n)) }
    expect(compilable_view("VStack {\n#{codes.join("\n")}\n}")).to compile_as_swift
  end

  it 'leaves fontWeight "600" as a name (stringIsLiteral) and a binding as a binding' do
    named = emit({ 'type' => 'Label', 'text' => 'a', 'fontWeight' => '600' })
    expect(named).to include('.semibold')
    bound = emit({ 'type' => 'Label', 'text' => 'a', 'fontSize' => '@{size}' })
    expect(bound).to include('size')
  end
end
