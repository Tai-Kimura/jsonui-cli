# frozen_string_literal: true

require 'core/attribute_validator'

# A decimal string on a number-typed attribute is read as the number it spells,
# and the author is told to write the number; any other string where only a
# number reads is named (ticket jui-string-number-attributes-read-as-numbers,
# 2.6.18). The rule is the shared validator's (lib/core/attribute_validator_core.rb,
# byte-identical in all three toolchains).
RSpec.describe SjuiTools::Core::AttributeValidator do
  let(:validator) { described_class.new }

  def warnings_for(node)
    validator.validate({ 'width' => 10, 'height' => 10 }.merge(node), nil, 'vertical')
  end

  it 'reads "1.5" on cornerRadius as 1.5 and asks for the number' do
    w = warnings_for('type' => 'View', 'cornerRadius' => '1.5')
    expect(w).to eq(["[View] Attribute 'cornerRadius' in 'View' is the string \"1.5\": it is read as the number 1.5 — " \
                     'write it as a number (1.5)'])
  end

  it 'reads the decimal items of a paddings array and accepts the array' do
    w = warnings_for('type' => 'View', 'paddings' => ['8', 16])
    expect(w).to eq(["[View] Attribute 'paddings[0]' in 'View' is the string \"8\": it is read as the number 8 — " \
                     'write it as a number (8)'])
  end

  it 'warns on weight "2" (it reads as 2) though weight declares strings' do
    w = validator.validate({ 'type' => 'View', 'weight' => '2', 'width' => 0, 'height' => 10 }, nil, 'horizontal')
    expect(w.grep(/'weight'.*read as the number 2/).size).to eq(1)
  end

  it 'names a string that does not read as a number, instead of a bare type mismatch' do
    %w[1e3 .5 NaN 1.5px].push(' 2 ').each do |s|
      w = warnings_for('type' => 'View', 'cornerRadius' => s)
      expect(w.size).to eq(1), "#{s.inspect}: #{w}"
      expect(w.first).to include("got string #{s.inspect}, which does not read as a number")
    end
    w = validator.validate({ 'type' => 'View', 'weight' => 'heavy', 'width' => 0, 'height' => 10 }, nil, 'horizontal')
    expect(w.grep(/'weight'.*does not read as a number/).size).to eq(1)
  end

  it 'keeps fontWeight "600" and "bold" as names (stringIsLiteral) — no warning' do
    %w[600 bold].each do |fw|
      expect(warnings_for('type' => 'Label', 'text' => 't', 'fontWeight' => fw)).to be_empty
    end
  end

  it 'leaves a binding and an enum keyword alone' do
    expect(warnings_for('type' => 'View', 'cornerRadius' => '@{radius}')).to be_empty
    expect(validator.validate({ 'type' => 'View', 'width' => 'matchParent', 'height' => '10' }, nil, 'vertical'))
      .to eq(["[View] Attribute 'height' in 'View' is the string \"10\": it is read as the number 10 — write it as a number (10)"])
  end
end
