# frozen_string_literal: true

require 'json'
require 'tmpdir'
require 'fileutils'
require 'stringio'
require 'compose/data_model_updater'
require 'core/config_manager'
require 'core/project_finder'

# "usedInCode": true on a data item only keeps the validator's never-used warning off it (ticket
# binding-validator-unused-data-read-only-by-handwritten-code): the generator ignores the key, and the Data it
# writes — and what it prints — is the same with the key, with any other value, and without it.
RSpec.describe 'a data item that writes usedInCode (kjui)' do
  let(:dir) { Dir.mktmpdir('data_used_in_code') }

  before do
    %w[Layouts Data Styles].each { |d| FileUtils.mkdir_p(File.join(dir, d)) }
    allow(KjuiTools::Core::ConfigManager).to receive(:load_config).and_return(
      'source_directory' => '', 'layouts_directory' => 'Layouts', 'data_directory' => 'Data',
      'styles_directory' => 'Styles', 'package_name' => 'com.example.app', 'mode' => 'compose'
    )
    allow(KjuiTools::Core::ProjectFinder).to receive(:get_full_source_path).and_return(dir)
  end

  # The Data walk loads the project's type map (none here) into the TypeConverter; put back what was there.
  around do |example|
    converter = KjuiTools::Core::TypeConverter
    had = converter.instance_variable_defined?(:@project_type_map)
    saved = converter.instance_variable_get(:@project_type_map) if had
    example.run
  ensure
    if had
      converter.instance_variable_set(:@project_type_map, saved)
    elsif converter.instance_variable_defined?(:@project_type_map)
      converter.remove_instance_variable(:@project_type_map)
    end
  end

  after { FileUtils.rm_rf(dir) }

  # [printed, ScreenData.kt] for a screen whose rowKey item carries *extra*
  def build(extra)
    item = { 'name' => 'rowKey', 'class' => 'String', 'defaultValue' => '' }.merge(extra)
    File.write(File.join(dir, 'Layouts', 'screen.json'), JSON.generate(
      'type' => 'View', 'id' => 'root',
      'child' => [{ 'data' => [{ 'name' => 'title', 'class' => 'String', 'defaultValue' => '' }, item] },
                  { 'type' => 'Label', 'id' => 'l', 'text' => '@{title}' }]
    ))
    FileUtils.rm_f(File.join(dir, 'Data', 'ScreenData.kt'))
    out = StringIO.new
    $stdout = out
    KjuiTools::Compose::DataModelUpdater.new.send(:process_json_file, File.join(dir, 'Layouts', 'screen.json'))
    [out.string.gsub(/\e\[[0-9;]*m/, ''), File.read(File.join(dir, 'Data', 'ScreenData.kt'))]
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
    expect(build('usedInCode' => true).last).to compile_as_kotlin
  end
end
