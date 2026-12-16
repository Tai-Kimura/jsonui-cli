# frozen_string_literal: true

require 'json'
require_relative '../../lib/core/numeric_string'

# A decimal string on a number-typed attribute is the number it spells
# (ticket jui-string-number-attributes-read-as-numbers, 2.6.18). The cases are
# shared/core/numeric_string_vectors.json; kjui_tools and rjui_tools hold
# byte-identical copies of the reader (shared_core_mirror_spec).
RSpec.describe JsonUIShared::NumericString do
  vectors_path = File.expand_path('../../../shared/core/numeric_string_vectors.json', __dir__)
  vectors = File.exist?(vectors_path) ? JSON.parse(File.read(vectors_path)) : { 'accept' => [], 'reject' => [] }

  vectors['accept'].each do |c|
    it "reads #{c['string'].inspect} as #{c['number']}" do
      got = described_class.read(c['string'])
      expect(got).to eq(c['number'])
      expect(got).to be_a(c['integral'] ? Integer : Float)
    end
  end

  vectors['reject'].each do |s|
    it "reads #{s.inspect} as no number" do
      expect(described_class.read(s)).to be_nil
    end
  end

  describe '.fold' do
    it 'reads a single value, array items and responsive overrides of number-typed attributes' do
      node = { 'type' => 'View', 'cornerRadius' => '2.5', 'paddings' => ['8', 16, '1.5'], 'width' => '100',
               'responsive' => { 'compact' => { 'padding' => '4' } } }
      folded = described_class.fold(node)
      expect(folded).to eq('type' => 'View', 'cornerRadius' => 2.5, 'paddings' => [8, 16, 1.5], 'width' => 100,
                           'responsive' => { 'compact' => { 'padding' => 4 } })
      expect(node['cornerRadius']).to eq('2.5') # the input is not changed
    end

    it 'reads weight "2" as 2 (stringIsLiteral false)' do
      expect(described_class.fold({ 'type' => 'View', 'weight' => '2' })['weight']).to eq(2)
    end

    it 'leaves fontWeight "600" and "bold" as written on every section (stringIsLiteral true)' do
      %w[Label Button CheckBox IconLabel].each do |type|
        %w[600 bold].each do |w|
          node = { 'type' => type, 'fontWeight' => w }
          expect(described_class.fold(node)).to equal(node), "#{type} fontWeight #{w}"
        end
      end
    end

    it 'never touches a binding, a non-decimal string, or a string-typed attribute' do
      node = { 'type' => 'Label', 'fontSize' => '@{size}', 'cornerRadius' => '1e3', 'width' => 'matchParent',
               'height' => '1.5px', 'text' => '12', 'id' => '7' }
      expect(described_class.fold(node)).to equal(node)
    end

    it 'decides by the section the node is drawn as (a type-synonym, an _alias_of section, else common)' do
      expect(described_class.definition_for('Label', 'fontWeight')['stringIsLiteral']).to be(true)
      expect(described_class.definition_for('Label', 'cornerRadius')).to eq(described_class.definitions.dig('common', 'cornerRadius'))
      expect(described_class.definition_for(nil, 'weight')['stringIsLiteral']).to be(false)
    end
  end
end
