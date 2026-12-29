# frozen_string_literal: true

require 'json'
require 'tmpdir'
require 'fileutils'
require 'stringio'
require 'swiftui/data_model_updater'

# "usedInCode": true on a data item only keeps the validator's never-used warning off it (ticket
# binding-validator-unused-data-read-only-by-handwritten-code): the generator ignores the key, and the Data it
# writes — and what it prints — is the same with the key, with any other value, and without it.
RSpec.describe 'a data item that writes usedInCode (sjui)' do
  let(:dir) { Dir.mktmpdir('data_used_in_code') }

  before do
    %w[Layouts Data Styles].each { |d| FileUtils.mkdir_p(File.join(dir, d)) }
    allow(SjuiTools::Core::ConfigManager).to receive(:load_config).and_return(
      'layouts_directory' => 'Layouts', 'data_directory' => 'Data', 'styles_directory' => 'Styles'
    )
    allow(SjuiTools::Core::ProjectFinder).to receive(:get_full_source_path).and_return(dir)
  end

  after { FileUtils.rm_rf(dir) }

  # [printed, ScreenData.swift] for a screen whose rowKey item carries *extra*
  def build(extra)
    item = { 'name' => 'rowKey', 'class' => 'String', 'defaultValue' => '' }.merge(extra)
    File.write(File.join(dir, 'Layouts', 'screen.json'), JSON.generate(
      'type' => 'View', 'id' => 'root',
      'child' => [{ 'data' => [{ 'name' => 'title', 'class' => 'String', 'defaultValue' => '' }, item] },
                  { 'type' => 'Label', 'id' => 'l', 'text' => '@{title}' }]
    ))
    FileUtils.rm_f(File.join(dir, 'Data', 'ScreenData.swift'))
    out = StringIO.new
    $stdout = out
    SjuiTools::SwiftUI::DataModelUpdater.new.send(:process_json_file, File.join(dir, 'Layouts', 'screen.json'))
    [out.string.gsub(/\e\[[0-9;]*m/, ''), File.read(File.join(dir, 'Data', 'ScreenData.swift'))]
  ensure
    $stdout = STDOUT
  end

  it 'writes the same Data with usedInCode true, false, or absent' do
    without = build({})
    expect(without[1]).to include('rowKey')
    expect(build('usedInCode' => true)).to eq(without)
    expect(build('usedInCode' => false)).to eq(without)
  end

  it 'writes Data that compiles with the key' do
    data = build('usedInCode' => true).last.lines.reject { |l| l.start_with?('import ') }.join

    expect("#{EmittedSwift::LIBRARY_STUBS}\n#{data}").to compile_as_swift.with_imports('SwiftUI')
  end
end
