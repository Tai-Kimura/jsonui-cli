# frozen_string_literal: true

require 'json'
require_relative '../spec_helper'
require 'react/react_generator'
require 'react/tailwind_mapper'
require_relative '../support/typescript_compiler'

# A decimal string on a number-typed attribute is drawn as the number it spells
# (ticket jui-string-number-attributes-read-as-numbers, 2.6.18). Until 2.6.18
# rjui read it as a Tailwind scale step ("1.5" -> pt-1.5, 6px; "2" -> 8px), and a
# single-value padding / margins and a width / height written as a bare number
# string drew nothing. The generator reads it at component dispatch, next to
# the `bind` fold, and the mappers read it the same way when called directly.
RSpec.describe 'rjui: a decimal string is drawn as its number' do
  let(:generator) { RjuiTools::React::ReactGenerator.new({ 'use_tailwind' => true, 'typescript' => true }) }
  let(:mapper) { RjuiTools::React::TailwindMapper }

  def emit(node)
    generator.send(:convert_component, { 'id' => 'p' }.merge(node), 2).to_s
  end

  def self.view(attrs)
    { 'type' => 'View', 'child' => [{ 'type' => 'Label', 'text' => 'a' }] }.merge(attrs)
  end

  cases = {
    'paddings scalar' => view('paddings' => 1.5),
    'paddings [v, h]' => view('paddings' => [1.5, 2]),
    'paddings [t, r, b, l]' => view('paddings' => [1, 2, 3, 4.5]),
    'paddingTop' => view('paddingTop' => 1.5),
    'margins scalar' => view('margins' => 2),
    'topMargin' => view('topMargin' => 2.5),
    'spacing' => view('spacing' => 2, 'orientation' => 'vertical'),
    'cornerRadius' => view('cornerRadius' => 8),
    'width and height' => view('width' => 120, 'height' => 40.5),
    'minWidth and maxHeight' => view('minWidth' => 10, 'maxHeight' => 200),
    'weight' => view('weight' => 2, 'width' => 0),
    'Label fontSize' => { 'type' => 'Label', 'text' => 'a', 'fontSize' => 13.5 }
  }

  define_method(:cases) { cases }

  def as_strings(node)
    node.to_h do |key, value|
      next [key, value] if %w[type child text orientation].include?(key)

      [key, value.is_a?(Array) ? value.map(&:to_s) : (value.is_a?(Numeric) ? value.to_s : value)]
    end
  end

  cases.each do |label, node|
    it "#{label}: the string spelling generates the number's code" do
      expect(emit(as_strings(node))).to eq(emit(node))
    end
  end

  it 'writes the cases, written as strings, as code that compiles', :typescript_compile do
    drawn = cases.values.each_with_index.map { |node, i| emit(as_strings(node).merge('id' => "p#{i}")) }
    source = "const data = {} as { [key: string]: any };\nexport const view = (\n  <div>\n#{drawn.join("\n")}\n  </div>\n);\n"
    expect(source).to compile_as_typescript
  end

  it 'no longer reads a decimal string as a Tailwind scale step' do
    expect(mapper.map_padding_array(%w[1.5 2])).to eq('py-[0.09375rem] px-[0.125rem]')
    expect(mapper.map_individual_paddings('1.5', nil, nil, nil)).to eq('pt-[0.09375rem]')
    expect(mapper.map_gap('2')).to eq('gap-[0.125rem]')
  end

  it 'draws a single-value padding, margins, width and height written as a string (they drew nothing)' do
    expect(mapper.map_padding('8')).to eq('p-[0.5rem]')
    expect(mapper.map_margin('8')).to eq('m-[0.5rem]')
    expect(mapper.map_width('100')).to eq('w-[100px]')
    expect(mapper.map_height('40.5')).to eq('h-[40.5px]')
    expect(mapper.map_corner_radius('8')).to eq('rounded-lg')
  end

  it 'passes any other string through as before, and leaves fontWeight "600" as written' do
    expect(mapper.map_width('50%')).to eq('w-[50%]')
    expect(mapper.map_padding_array(%w[1e3 2])).to eq('py-1e3 px-[0.125rem]')
    expect(emit({ 'type' => 'Label', 'text' => 'a', 'fontWeight' => '600' })).to include('600')
  end
end
