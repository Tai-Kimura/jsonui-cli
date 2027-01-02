# frozen_string_literal: true

require_relative '../../support/generated_text_inputs'

RSpec.describe 'kjui codegen: the text inputs KotlinJsonUI draws' do
  it 'the file KotlinJsonUI runs is what the generator emits' do
    expect(File.read(GeneratedTextInputs::PATH)).to eq(GeneratedTextInputs.source),
                                                    'write it again with kjui_tools/spec/support/generated_text_inputs.rb, and copy the file to KotlinJsonUI'
  end
end
