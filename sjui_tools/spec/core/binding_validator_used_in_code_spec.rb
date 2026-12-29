# frozen_string_literal: true

require_relative '../../lib/core/binding_validator'

# A data item that writes "usedInCode": true is read by hand-written code only: the generated Data must declare it
# for that code to get its value, so the layout cannot drop it, and "defined but never used" was printed on every
# build (ticket binding-validator-unused-data-read-only-by-handwritten-code). Only the JSON true counts, and only
# the never-used warning is left off; the item is still the layout's data for every other check.
RSpec.describe SjuiTools::Core::BindingValidator, '(usedInCode)' do
  subject(:validator) { described_class.new }

  let(:other_platform) { 'kotlin' }

  def never_used(warnings, name)
    warnings.select { |w| w.include?("Data property '#{name}'") && w.include?('never used') }
  end

  def layout(data, child = { 'type' => 'Label', 'id' => 'l', 'text' => '@{shown}' })
    { 'type' => 'View', 'id' => 'root', 'data' => [{ 'name' => 'shown', 'class' => 'String' }] + data, 'child' => [child] }
  end

  it 'does not warn about an item that writes usedInCode: true' do
    warnings = validator.validate(layout([{ 'name' => 'rowKey', 'class' => 'String', 'usedInCode' => true }]), 'a.json')
    expect(never_used(warnings, 'rowKey')).to be_empty, warnings.join("\n")
  end

  [false, 'true', 1, nil].each do |value|
    it "warns as before when usedInCode is #{value.inspect}" do
      warnings = validator.validate(layout([{ 'name' => 'rowKey', 'class' => 'String', 'usedInCode' => value }]), 'a.json')
      expect(never_used(warnings, 'rowKey')).to eq(["[a.json] Data property 'rowKey' is defined but never used in bindings, shared_data, or data."])
    end
  end

  it 'still names another item nothing uses' do
    warnings = validator.validate(layout([{ 'name' => 'rowKey', 'class' => 'String', 'usedInCode' => true },
                                          { 'name' => 'orphan', 'class' => 'String' }]), 'a.json')
    expect(never_used(warnings, 'rowKey')).to be_empty
    expect(never_used(warnings, 'orphan').size).to eq(1)
    expect(never_used(warnings, 'shown')).to be_empty
  end

  it 'reads the key on a data-only child (no type)' do
    json = layout([], { 'type' => 'View', 'id' => 'box',
                        'child' => [{ 'data' => [{ 'name' => 'rowKey', 'class' => 'String', 'usedInCode' => true },
                                                 { 'name' => 'orphan', 'class' => 'String' }] },
                                    { 'type' => 'Label', 'id' => 'l', 'text' => '@{shown}' }] })
    warnings = validator.validate(json, 'a.json')
    expect(never_used(warnings, 'rowKey')).to be_empty, warnings.join("\n")
    expect(never_used(warnings, 'orphan').size).to eq(1)
  end

  it 'reads the key in a cell' do
    cell = { 'type' => 'View', 'id' => 'cell_root',
             'data' => [{ 'name' => 'rowKey', 'class' => 'String', 'usedInCode' => true },
                        { 'name' => 'orphan', 'class' => 'String' }],
             'child' => [{ 'type' => 'Label', 'id' => 'cl', 'text' => 'x' }] }
    json = layout([], { 'type' => 'Collection', 'id' => 'list', 'sections' => [{ 'cell' => cell }] })
    warnings = validator.validate(json, 'a.json')
    expect(never_used(warnings, 'rowKey')).to be_empty, warnings.join("\n")
    expect(never_used(warnings, 'orphan').size).to eq(1)
  end

  it "does not read the key on an item of another platform" do
    json = layout([{ 'name' => 'rowKey', 'class' => 'String', 'platform' => other_platform, 'usedInCode' => true },
                   { 'name' => 'rowKey', 'class' => 'String' }])
    warnings = validator.validate(json, 'a.json')
    expect(never_used(warnings, 'rowKey').size).to eq(1), warnings.join("\n")
  end

  it 'keeps the item for the type checks, and says nothing when the layout uses it too' do
    json = layout([{ 'name' => 'moreShown', 'class' => 'Bool', 'usedInCode' => true }],
                  { 'type' => 'View', 'id' => 'v', 'visibility' => '@{moreShown}',
                    'child' => [{ 'type' => 'Label', 'id' => 'l', 'text' => '@{shown}' }] })
    warnings = validator.validate(json, 'a.json')
    expect(warnings.count { |w| w.include?('appears to be Boolean') }).to eq(1), warnings.join("\n")
    expect(never_used(warnings, 'moreShown')).to be_empty
  end
end
