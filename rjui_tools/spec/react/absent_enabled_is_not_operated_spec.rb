# frozen_string_literal: true

require_relative '../spec_helper'
require_relative '../support/configuration_runtime'
require 'json'
require 'open3'
require 'tmpdir'
require_relative '../support/headless_chromium'
require_relative '../support/typescript_compiler'
require 'react/converters/button_converter'
require 'react/converters/text_field_converter'
require 'react/converters/select_box_converter'

# A bound `enabled` with no value, operated (jsonui-cli ticket ios-android-disabledbackground-four-older-differences):
# `@{on}` is disabled, `@{!on}` and `@{on ?? true}` are enabled. The converters' JSX in headless Chromium, with a real
# mouse and keyboard: the Button pressed, the TextField typed in, the SelectBox focused and its next row picked by key.
RSpec.describe 'rjui: a part whose enabled has no value (in a browser)' do
  conv = RjuiTools::React::Converters
  parts = {
    'button' => [conv::ButtonConverter, { 'type' => 'Button', 'text' => 'Go', 'width' => 100, 'height' => 40, 'onClick' => '@{go}' }],
    'field' => [conv::TextFieldConverter, { 'type' => 'TextField', 'width' => 100, 'height' => 40 }],
    'select' => [conv::SelectBoxConverter, { 'type' => 'SelectBox', 'width' => 100, 'height' => 40, 'items' => %w[a b c] }]
  }.freeze
  forms = { 'absent' => ['@{on}', false], 'neg' => ['@{!on}', true], 'default' => ['@{on ?? true}', true], 'undeclared' => [nil, true] }.freeze

  elements = lambda do |typescript: false|
    parts.keys.product(forms.keys).to_h do |part, form|
      converter, json = parts[part]
      id = "#{part}_#{form}"
      [id, converter.new({ 'id' => id, 'enabled' => forms[form].first }.compact.merge(json), { 'use_tailwind' => true, 'typescript' => typescript }).convert.strip]
    end
  end

  def support = File.expand_path('../support', __dir__)
  def node_modules = File.join(support, 'node_modules')

  def operate(elements)
    Dir.mktmpdir('rjui_absent_enabled') do |dir|
      refs = elements.values.join.scan(/ref=\{(\w+)\}/).flatten.uniq
      File.write(File.join(dir, 'app.jsx'), <<~JSX)
        #{ConfigurationRuntime.global_js}
        const h = (tag, props, ...kids) => {
          const el = document.createElement(tag);
          for (const [k, v] of Object.entries(props || {})) {
            if (k === 'disabled') el.disabled = !!v;
            else if (k === 'id') el.id = v;
            else if (k === 'onClick') el.addEventListener('click', v);
          }
          for (const c of kids.flat(Infinity)) if (c != null && c !== false) el.append(c.nodeType ? c : String(c));
          return el;
        };
        const ColorManager = { resolveColor: (c) => c, cssColor: (c) => c };
        #{refs.map { |r| "const #{r} = {};" }.join(' ')}
        window.pressed = {};
        for (const [id, draw] of Object.entries({ #{elements.map { |id, jsx| "#{id}: (data) => (#{jsx})" }.join(",\n")} })) {
          const box = document.createElement('div');
          box.append(draw({ go: () => { window.pressed[id] = true; } }));
          document.body.append(box);
        }
      JSX
      log, st = Open3.capture2e(File.join(node_modules, '.bin/esbuild'), File.join(dir, 'app.jsx'), '--bundle', '--jsx-factory=h', "--outfile=#{File.join(dir, 'app.js')}")
      raise "esbuild: #{log}" unless st.success?

      File.write(File.join(dir, 'page.html'), '<html><body><script src="app.js"></script></body></html>')
      File.write(File.join(dir, 'operate.js'), <<~JS)
        const { chromium } = require('playwright');
        (async () => {
          const browser = await chromium.launch({ executablePath: #{HeadlessChromium.path.to_json} });
          const page = await browser.newPage();
          await page.goto('file://#{File.join(dir, 'page.html')}');
          const out = {};
          for (const id of #{elements.keys.to_json}) {
            const box = await page.locator('#' + id).boundingBox();
            await page.evaluate(() => document.activeElement && document.activeElement.blur());
            const was = await page.evaluate((i) => document.getElementById(i).value, id);
            // (a SelectBox by focus and key: its open list is the system's, outside the page)
            if (id.startsWith('select')) await page.evaluate((i) => document.getElementById(i).focus(), id);
            else await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
            if (id.startsWith('field')) await page.keyboard.type('z');
            if (id.startsWith('select')) await page.keyboard.press('b');
            out[id] = await page.evaluate(([i, w]) => i.startsWith('button') ? !!window.pressed[i] : document.getElementById(i).value !== w, [id, was]);
          }
          console.log('AT' + JSON.stringify(out));
          await browser.close();
        })();
      JS
      log, st = Open3.capture2e({ 'NODE_PATH' => node_modules }, 'node', File.join(dir, 'operate.js'), chdir: support)
      raise "playwright: #{log}" unless st.success?

      JSON.parse(log[/AT(\{.*\})/, 1] || raise("no result in:\n#{log}"))
    end
  end

  it 'is operated exactly where its enabled reads true', :aggregate_failures do
    HeadlessChromium.ensure!(self)
    unless %w[.bin/esbuild playwright].all? { |p| File.exist?(File.join(node_modules, p)) }
      reason = 'esbuild / playwright are not installed under spec/support'
      raise "#{reason} — #{HeadlessChromium::REQUIRE_ENV}=1 says this run installed them" if HeadlessChromium.required?

      skip reason
    end

    wanted = parts.keys.product(forms.to_a).to_h { |part, (form, (_, on))| ["#{part}_#{form}", on] }
    expect(operate(elements.call)).to eq(wanted)
  end

  it 'the emit compiles as TypeScript', :typescript_compile do
    drawn = elements.call(typescript: true).values
    ambient = TypeScriptCompiler::AMBIENT + <<~TS
      declare const data: Record<string, any>;
      #{drawn.join.scan(/ref=\{(\w+)\}/).flatten.uniq.map { |r| "declare const #{r}: any;" }.join(' ')}
      declare namespace React { type CSSProperties = { [property: string]: string | number | undefined } }
    TS
    expect(TypeScriptCompiler.component(*drawn)).to compile_as_typescript.with_ambient(ambient)
  end
end
