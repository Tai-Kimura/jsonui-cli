# frozen_string_literal: true

require_relative '../spec_helper'
require_relative '../support/configuration_runtime'
require 'json'
require 'open3'
require 'tmpdir'
require_relative '../support/headless_chromium'
require_relative '../support/typescript_compiler'
require 'react/converters/button_converter'
require 'react/converters/view_converter'

# The press animation on the web (animate / animation on a Button or an onClick
# View; jsonui-cli docs/plans 2026-12-24-button-press-animation-design.md):
# the classes the converters write, and — drawn for real in headless Chromium
# with Tailwind compiling them — that the node shrinks and fades while pressed,
# that a press released at its edge still clicks it, that a disabled or gated
# node does not move, that a View stays still for a press on a tappable child,
# and that reduce motion stops the shrink and keeps the fade.
module PressAnimationWeb
  CONV = RjuiTools::React::Converters
  SUPPORT = File.expand_path('../support', __dir__)
  CASES = {
    'btn' => [CONV::ButtonConverter, { 'type' => 'Button', 'text' => 'Go', 'width' => 350, 'height' => 50, 'background' => '#3366ff', 'onClick' => '@{go}', 'animate' => true }],
    'plain' => [CONV::ButtonConverter, { 'type' => 'Button', 'text' => 'Go', 'width' => 350, 'height' => 50, 'background' => '#3366ff', 'onClick' => '@{go}' }],
    'off' => [CONV::ButtonConverter, { 'type' => 'Button', 'text' => 'Go', 'width' => 350, 'height' => 50, 'background' => '#3366ff', 'onClick' => '@{go}', 'animate' => true, 'enabled' => '@{off}' }],
    'gated' => [CONV::ButtonConverter, { 'type' => 'Button', 'text' => 'Go', 'width' => 350, 'height' => 50, 'background' => '#3366ff', 'onClick' => '@{go}', 'animate' => true, 'canTap' => '@{off}' }],
    'card' => [CONV::ViewConverter, { 'type' => 'View', 'width' => 300, 'paddings' => [16, 16, 16, 16], 'background' => '#dddddd', 'onClick' => '@{go}', 'animate' => true,
                                                       'child' => [{ 'type' => 'Button', 'id' => 'cardKid', 'text' => 'k', 'width' => 100, 'height' => 40, 'onClick' => '@{go}' }] }],
    # an animated Button and an animated View inside an opaque tappable parent: the parent's background must not
    # take the grown edge (a negative z-index ::before without a stacking context goes under it)
    'opaque' => [CONV::ViewConverter, { 'type' => 'View', 'orientation' => 'vertical', 'background' => '#ffffff', 'paddings' => [24, 24, 24, 24], 'onClick' => '@{go}', 'child' => [
      { 'type' => 'Button', 'id' => 'opaqueBtn', 'text' => 'Go', 'width' => 200, 'height' => 50, 'background' => '#3366ff', 'onClick' => '@{go}', 'animate' => true },
      { 'type' => 'View', 'id' => 'opaqueView', 'width' => 200, 'height' => 50, 'background' => '#33aa33', 'onClick' => '@{go}', 'animate' => true }
    ] }],
    # a moving View with a bound tapBackground: nil fades its own background, a colour is that colour (as iOS and Android)
    'tapNil' => [CONV::ViewConverter, { 'type' => 'View', 'width' => 200, 'height' => 50, 'background' => '#33aa33', 'tapBackground' => '@{noTap}', 'onClick' => '@{go}', 'animate' => true }],
    'tapSet' => [CONV::ViewConverter, { 'type' => 'View', 'width' => 200, 'height' => 50, 'background' => '#33aa33', 'tapBackground' => '@{tapColor}', 'onClick' => '@{go}', 'animate' => true }]
  }.freeze
  VARIANT = '[&:active:not(:has(:is(button,a,input,select,textarea,[role=button],[tabindex],.cursor-pointer):active))]'

  def self.jsx(converter, json, config = {}, typescript: false)
    converter.new(json, { 'use_tailwind' => true, 'typescript' => typescript }.merge(config)).convert.strip
  end

  def self.classes(jsx)
    jsx[/className=(?:"([^"]*)"|\{`(.*?)`\})/m, 1] || jsx[/className=(?:"([^"]*)"|\{`(.*?)`\})/m, 2]
  end
end

RSpec.describe 'rjui press animation' do
  let(:conv) { PressAnimationWeb::CONV }
  def jsx(*args) = PressAnimationWeb.jsx(*args)

  describe 'what is written' do
    it 'leaves a Button and a View that write neither exactly as before' do
      button = jsx(conv::ButtonConverter, { 'type' => 'Button', 'text' => 'Go', 'background' => '#3366ff', 'tapBackground' => '#ff0000', 'onClick' => '@{go}' })
      expect(button).to include('className="bg-[#3366ff] cursor-pointer transition-colors hover:bg-[#ff0000] active:bg-[#ff0000]')
      expect(button).not_to match(/scale|before:/)
      view = jsx(conv::ViewConverter, { 'type' => 'View', 'background' => '#eeeeee', 'tapBackground' => '#cccccc', 'onClick' => '@{go}' })
      expect(view).to include('active:bg-[#cccccc] transition-colors')
      expect(view).not_to match(/scale|before:/)
    end

    it 'reads animate and animation on a Button: shrink, fade, the grown hit area and relative' do
      out = jsx(conv::ButtonConverter, { 'type' => 'Button', 'text' => 'Go', 'background' => '#3366ff', 'onClick' => '@{go}', 'animate' => true })
      %w[relative transition-[color,background-color,scale] duration-[100ms] active:scale-[0.95]
         motion-reduce:active:scale-100 active:isolate active:before:content-[''] active:before:absolute
         active:before:-z-10 active:before:inset-[-2.63%] active:bg-[#3366ff]/80].each { |c| expect(out).to include(c) }
      expect(out).not_to include('transition-colors')
      # every ::before class only while pressed: Tailwind 4 gives ::before its content with any of them
      expect(PressAnimationWeb.classes(out).split.grep(/before:/)).to all(start_with('active:'))

      obj = jsx(conv::ButtonConverter, { 'type' => 'Button', 'text' => 'Go', 'background' => '#3366ff', 'tapBackground' => '#ff0000', 'onClick' => '@{go}',
                                         'animation' => { 'type' => 'scale', 'scale' => 0.9, 'opacity' => 0.7, 'duration' => 150 } })
      %w[duration-[150ms] active:scale-[0.9] active:before:inset-[-5.56%] active:bg-[#ff0000]/70].each { |c| expect(obj).to include(c) }
      expect(obj).not_to include('active:bg-[#ff0000] ') # the tap colour is drawn with the press, faded
    end

    it 'reads animate on an onClick View, held off while a tappable child is pressed' do
      out = jsx(conv::ViewConverter, { 'type' => 'View', 'onClick' => '@{go}', 'background' => '#eeeeee', 'tapBackground' => '#cccccc', 'animate' => true })
      v = PressAnimationWeb::VARIANT
      ["#{v}:scale-[0.95]", "motion-reduce:#{v}:scale-100", "#{v}:before:content-['']", "#{v}:bg-[#cccccc]/80", 'relative'].each do |c|
        expect(out).to include(c)
      end
      expect(out).not_to include('active:bg-[#cccccc]') # the plain tap colour is replaced by the press's
    end

    it 'draws nothing for animate false, animation none, or a View nothing taps' do
      [
        [conv::ButtonConverter, { 'type' => 'Button', 'text' => 'Go', 'onClick' => '@{go}', 'animate' => false, 'animation' => 'scale' }],
        [conv::ButtonConverter, { 'type' => 'Button', 'text' => 'Go', 'onClick' => '@{go}', 'animation' => 'none' }],
        [conv::ButtonConverter, { 'type' => 'Button', 'text' => 'Go', 'onClick' => '@{go}', 'animation' => { 'type' => 'none' } }],
        [conv::ViewConverter, { 'type' => 'View', 'background' => '#eeeeee', 'animate' => true }]
      ].each { |c, j| expect(jsx(c, j)).not_to match(/scale-|before:/), j.inspect }
    end

    it 'does not move a node that cannot be tapped (a literal false), and gates it on a binding' do
      %w[enabled canTap userInteractionEnabled].each do |gate|
        out = jsx(conv::ButtonConverter, { 'type' => 'Button', 'text' => 'Go', 'onClick' => '@{go}', 'animate' => true, gate => false })
        expect(out).not_to match(/scale-|before:/), gate
        view = jsx(conv::ViewConverter, { 'type' => 'View', 'onClick' => '@{go}', 'animate' => true, gate => false })
        expect(view).not_to match(/scale-|before:/), "View #{gate}"
      end
      out = jsx(conv::ButtonConverter, { 'type' => 'Button', 'text' => 'Go', 'onClick' => '@{go}', 'animate' => true, 'enabled' => '@{on}', 'canTap' => '@{tap}' })
      # relative stays outside the gate (placing the node on and off would move its absolute children); while a
      # gate is false the node is drawn as an unanimated one
      expect(out).to match(/ relative \$\{\(data\.on\) && \(data\.tap\) \? "transition-[^"]*active:scale-\[0\.95\][^"]*" : "transition-colors"\}/)
      tapped = jsx(conv::ButtonConverter, { 'type' => 'Button', 'text' => 'Go', 'onClick' => '@{go}', 'tapBackground' => '#ff0000', 'animate' => true, 'canTap' => '@{tap}' })
      expect(tapped).to include(': "active:bg-[#ff0000] transition-colors"}')
      view = jsx(conv::ViewConverter, { 'type' => 'View', 'onClick' => '@{go}', 'tapBackground' => '#ff0000', 'animate' => true, 'userInteractionEnabled' => '@{ui}' })
      expect(view).to include(': "active:bg-[#ff0000] transition-colors"}')
    end

    it 'writes a bound tapBackground into the style when the press draws it (View and Button)' do
      view = jsx(conv::ViewConverter, { 'type' => 'View', 'onClick' => '@{go}', 'tapBackground' => '@{tap}', 'animate' => true })
      expect(view).to include("#{PressAnimationWeb::VARIANT}:bg-[var(--jui-tap-bg)]/80")
      expect(view).to include("'--jui-tap-bg': ColorManager.cssColor(data.tap)")
      button = jsx(conv::ButtonConverter, { 'type' => 'Button', 'text' => 'Go', 'onClick' => '@{go}', 'tapBackground' => '@{tap}', 'animate' => true })
      expect(button).to include('active:bg-[var(--jui-tap-bg)]/80')
      expect(button).to include("'--jui-tap-bg': ColorManager.cssColor(data.tap)")
      # a moving View with a background: a nil tap colour falls back to that background, faded (as iOS and Android)
      faded = jsx(conv::ViewConverter, { 'type' => 'View', 'onClick' => '@{go}', 'background' => '#eeeeee', 'tapBackground' => '@{tap}', 'animate' => true })
      expect(faded).to include("#{PressAnimationWeb::VARIANT}:bg-[var(--jui-tap-bg,var(--jui-press-base))]/80")
      expect(faded).to include("'--jui-tap-bg': ColorManager.cssColor(data.tap)", "'--jui-press-base': '#eeeeee'")
      bound_base = jsx(conv::ViewConverter, { 'type' => 'View', 'onClick' => '@{go}', 'background' => '@{bg}', 'tapBackground' => '@{tap}', 'animate' => true })
      expect(bound_base).to include("'--jui-press-base': ColorManager.cssColor(data.bg)")
    end

    it 'keeps the tap colour and its transition beside a registered name (the app adds to them)' do
      registered = { 'pressAnimations' => { 'brand' => { 'className' => 'active:rotate-1' } } }
      button = jsx(conv::ButtonConverter, { 'type' => 'Button', 'text' => 'Go', 'onClick' => '@{go}', 'tapBackground' => '#ff0000', 'animation' => 'brand' }, registered)
      %w[transition-colors active:bg-[#ff0000] active:rotate-1].each { |c| expect(PressAnimationWeb.classes(button).split).to include(c) }
      view = jsx(conv::ViewConverter, { 'type' => 'View', 'onClick' => '@{go}', 'tapBackground' => '#ff0000', 'animation' => 'brand' }, registered)
      %w[transition-colors active:bg-[#ff0000] active:rotate-1].each { |c| expect(PressAnimationWeb.classes(view).split).to include(c) }
    end

    it 'takes the kind default from rjui.config.json when neither is written' do
      button = { 'type' => 'Button', 'text' => 'Go', 'onClick' => '@{go}' }
      expect(jsx(conv::ButtonConverter, button, 'button' => { 'pressAnimate' => true })).to include('active:scale-[0.95]')
      expect(jsx(conv::ButtonConverter, button, 'button' => { 'pressAnimate' => true, 'pressAnimation' => { 'type' => 'scale', 'scale' => 0.9 } }))
        .to include('active:scale-[0.9]')
      view = { 'type' => 'View', 'onClick' => '@{go}' }
      expect(jsx(conv::ViewConverter, view, 'view' => { 'pressAnimate' => true })).to include("#{PressAnimationWeb::VARIANT}:scale-[0.95]")
      expect(jsx(conv::ViewConverter, view, 'button' => { 'pressAnimate' => true })).not_to include('scale-')
      # animate: true on a node reads the kind's default animation
      expect(jsx(conv::ButtonConverter, button.merge('animate' => true), 'button' => { 'pressAnimation' => { 'type' => 'scale', 'scale' => 0.8 } }))
        .to include('active:scale-[0.8]')
    end

    it 'writes a registered name as its className, and warns once for a name nothing registered' do
      registered = { 'pressAnimations' => { 'brand' => { 'className' => 'active:rotate-1' } } }
      out = jsx(conv::ButtonConverter, { 'type' => 'Button', 'text' => 'Go', 'onClick' => '@{go}', 'animation' => 'brand' }, registered)
      expect(out).to include('active:rotate-1')
      expect(out).not_to include('scale-')

      # once a build: the converters of one build share its config
      build = { 'use_tailwind' => true }
      expect(RjuiTools::Core::Logger).to receive(:warn).with(/animation 'nope' is not registered/).once
      2.times do
        out = conv::ButtonConverter.new({ 'type' => 'Button', 'text' => 'Go', 'onClick' => '@{go}', 'animation' => 'nope' }, build).convert
        expect(out).to include('active:scale-[0.95]') # the default
      end
    end

    it 'warns again in the next build: the names warned about are the build\'s, not the process\'s' do
      node = { 'type' => 'Button', 'text' => 'Go', 'onClick' => '@{go}', 'animation' => 'nope' }
      expect(RjuiTools::Core::Logger).to receive(:warn).with(/animation 'nope' is not registered/).twice
      2.times { conv::ButtonConverter.new(node, { 'use_tailwind' => true }).convert }
      expect(RjuiTools::React::Converters::PressAnimation.class_variables).to be_empty
    end

    it 'animates a View whose children are placed relatively (the grid / constraint path), gated the same' do
      kids = [{ 'type' => 'Label', 'id' => 'a', 'text' => 'A' }, { 'type' => 'Label', 'id' => 'b', 'text' => 'B', 'alignTopView' => 'a' }]
      out = jsx(conv::ViewConverter, { 'type' => 'View', 'width' => 200, 'height' => 100, 'onClick' => '@{go}', 'animate' => true, 'child' => kids })
      expect(out).to include("#{PressAnimationWeb::VARIANT}:scale-[0.95]")
      %w[enabled canTap userInteractionEnabled].each do |gate|
        still = jsx(conv::ViewConverter, { 'type' => 'View', 'width' => 200, 'height' => 100, 'onClick' => '@{go}', 'animate' => true, gate => false, 'child' => kids })
        expect(PressAnimationWeb.classes(still)).not_to match(/scale-|before:/), gate # the root's (its Labels have empty:before:)
      end
      gated = jsx(conv::ViewConverter, { 'type' => 'View', 'width' => 200, 'height' => 100, 'onClick' => '@{go}', 'animate' => true, 'canTap' => '@{tap}', 'child' => kids })
      expect(gated).to match(/\$\{\(data\.tap\) \? "transition-[^"]*:scale-\[0\.95\]/)
    end

    it 'adds no relative to an absolutely placed node (an overlay child)' do
      out = jsx(conv::ViewConverter, { 'type' => 'View', 'onClick' => '@{go}', 'animate' => true, '_overlay' => true })
      expect(out).to include('active:not(')
      expect(PressAnimationWeb.classes(out).split).not_to include('relative')
    end

    # The two generated facts the View's parent selector and its relative rest
    # on (design §3.4 web): every onClick View carries cursor-pointer, and an
    # absolute child's parent is always positioned, so adding relative moves no
    # absolute child.
    it 'gives every onClick View cursor-pointer' do
      [{ 'type' => 'View', 'onClick' => '@{go}' },
       { 'type' => 'View', 'onClick' => '@{go}', 'child' => [{ 'type' => 'Label', 'text' => 'x' }] },
       { 'type' => 'View', 'onClick' => '@{go}', 'child' => [{ 'type' => 'Switch', 'id' => 's' }] }].each do |j|
        expect(PressAnimationWeb.classes(jsx(conv::ViewConverter, j)).split).to include('cursor-pointer'), j.inspect
      end
    end

    it 'positions the parent of every absolute child it writes' do
      layout = { 'type' => 'View', 'width' => 200, 'height' => 100, 'child' => [
        { 'type' => 'View', 'width' => 40, 'height' => 40, 'alignTop' => true, 'alignLeft' => true },
        { 'type' => 'View', 'width' => 40, 'height' => 40, 'alignBottom' => true, 'alignRight' => true }
      ] }
      out = jsx(conv::ViewConverter, layout)
      outer = PressAnimationWeb.classes(out).split
      expect(out).to include('absolute').or include('col-start-1')
      expect(outer & %w[relative absolute fixed grid]).not_to be_empty, out
    end
  end

  it 'the emit compiles as TypeScript (static classes, a gated template, the View variant)', :typescript_compile do
    elements = PressAnimationWeb::CASES.map { |id, (c, j)| PressAnimationWeb.jsx(c, { 'id' => id }.merge(j), typescript: true) }
    elements << PressAnimationWeb.jsx(conv::ButtonConverter, { 'type' => 'Button', 'text' => 'Go', 'onClick' => '@{go}', 'animate' => true,
                                                             'enabled' => '@{on}', 'canTap' => '@{tap}' }, typescript: true)
    ambient = TypeScriptCompiler::AMBIENT + <<~TS
      declare const data: Record<string, any>;
      declare const ColorManager: { cssColor(c: unknown): string ; resolveColor(c: unknown): string };
      declare namespace React { type CSSProperties = { [property: string]: string | number | undefined } }
    TS
    expect(TypeScriptCompiler.component(*elements)).to compile_as_typescript.with_ambient(ambient)
  end

  describe 'drawn in a browser' do
    def node_modules = File.join(PressAnimationWeb::SUPPORT, 'node_modules')

    def tools_ready?
      %w[.bin/esbuild .bin/tailwindcss playwright].all? { |p| File.exist?(File.join(node_modules, p)) }
    end


    def draw
      Dir.mktmpdir('rjui_press') do |dir|
        elements = PressAnimationWeb::CASES.map { |id, (c, j)| jsx(c, { 'id' => id }.merge(j)) }
        File.write(File.join(dir, 'content.html'), elements.join("\n"))
        File.write(File.join(dir, 'in.css'), %(@import "#{node_modules}/tailwindcss/index.css" source(none);\n@source "./content.html";\n))
        log, st = Open3.capture2e(File.join(node_modules, '.bin/tailwindcss'), '-i', File.join(dir, 'in.css'), '-o', File.join(dir, 'out.css'))
        raise "tailwindcss: #{log}" unless st.success?

        File.write(File.join(dir, 'app.jsx'), <<~JSX)
          #{ConfigurationRuntime.global_js}
          window.clicks = {};
          const h = (tag, props, ...kids) => {
            const el = document.createElement(tag);
            for (const [k, v] of Object.entries(props || {})) {
              if (k === 'className') el.className = v;
              else if (k === 'style') for (const [p, x] of Object.entries(v)) { if (x == null) continue; /* React sets no undefined style */ if (p.startsWith('--')) el.style.setProperty(p, x); else el.style[p] = x; }
              else if (k === 'disabled') el.disabled = !!v;
              else if (k === 'id') el.id = v;
              else if (k === 'onClick') el.addEventListener('click', (e) => v(e));
            }
            for (const c of kids.flat()) if (c != null && c !== false) el.append(c.nodeType ? c : String(c));
            return el;
          };
          const ColorManager = { resolveColor: (c) => c, cssColor: (c) => c };
          const data = { off: false, go: () => {}, noTap: undefined, tapColor: '#ff0000' };
          document.addEventListener('click', (e) => { const t = e.target.closest('[id]'); if (t) window.clicks[t.id] = (window.clicks[t.id] || 0) + 1; }, true);
          for (const el of [#{elements.join(",\n")}]) { const box = document.createElement('div'); box.style.margin = '24px'; box.append(el); document.body.append(box); }
        JSX
        log, st = Open3.capture2e(File.join(node_modules, '.bin/esbuild'), File.join(dir, 'app.jsx'), '--bundle', '--jsx-factory=h', '--outfile=' + File.join(dir, 'app.js'))
        raise "esbuild: #{log}" unless st.success?

        File.write(File.join(dir, 'page.html'), %(<html><head><link rel="stylesheet" href="out.css"></head><body><script src="app.js"></script></body></html>))
        File.write(File.join(dir, 'read.js'), <<~JS)
          const { chromium } = require('playwright');
          (async () => {
            const browser = await chromium.launch({ executablePath: #{HeadlessChromium.path.to_json} });
            const out = {};
            for (const motion of ['no-preference', 'reduce']) {
              const page = await browser.newPage();
              await page.emulateMedia({ reducedMotion: motion });
              await page.goto('file://#{File.join(dir, 'page.html')}');
              const look = (id) => page.evaluate((i) => { const s = getComputedStyle(document.getElementById(i)); return [s.scale, s.backgroundColor]; }, id);
              const clicksAt = async (id, dxs) => {
                await page.evaluate(() => { window.clicks = {}; });
                for (const dx of dxs) await held(id, dx);
                return page.evaluate(() => window.clicks);
              };
              // dx from the left edge when >= 0, from the right edge when < 0; { x } from the left edge, outside too
              const held = async (id, dx, at) => {
                const b = await page.locator('#' + id).boundingBox();
                const x = typeof dx === 'object' ? dx.x : (dx >= 0 ? dx : b.width + dx);
                await page.mouse.move(b.x + x, b.y + b.height / 2); await page.mouse.down();
                await page.waitForTimeout(250);
                const got = await look(at || id);
                await page.mouse.up(); await page.waitForTimeout(250);
                return got;
              };
              const m = out[motion] = {};
              for (const id of ['btn', 'plain', 'off', 'gated']) m[id] = await held(id, 175);
              m.cardOwn = await held('card', -8);
              m.cardKid = await held('cardKid', 50, 'card');
              m.btnEdge = await clicksAt('btn', [2, -2]);
              // at rest the hit area is the node's own: 3px outside reaches nothing of it, and it has no ::before
              m.btnOutside = await clicksAt('btn', [{ x: -3 }, { x: 353 }]);
              m.restBefore = await page.evaluate(() => getComputedStyle(document.getElementById('btn'), '::before').content);
              m.opaqueBtnEdge = await clicksAt('opaqueBtn', [2, -2]);
              m.opaqueViewEdge = await clicksAt('opaqueView', [2, -2]);
              m.tapNil = await held('tapNil', 100);
              m.tapSet = await held('tapSet', 100);
              m.tapNilRest = await look('tapNil');
              const faded = (c) => page.evaluate((x) => { const d = document.createElement('div'); d.style.backgroundColor = `color-mix(in oklab, ${x} 80%, transparent)`; document.body.append(d); const v = getComputedStyle(d).backgroundColor; d.remove(); return v; }, c);
              m.fadedBase = await faded('#33aa33');
              m.fadedTap = await faded('#ff0000');
              await page.close();
            }
            console.log('AT' + JSON.stringify(out));
            await browser.close();
          })();
        JS
        log, st = Open3.capture2e({ 'NODE_PATH' => node_modules }, 'node', File.join(dir, 'read.js'), chdir: PressAnimationWeb::SUPPORT)
        raise "playwright: #{log}" unless st.success?

        JSON.parse(log[/AT(\{.*\})/, 1] || raise("no result in:\n#{log}"))
      end
    end

    it 'shrinks and fades while pressed, keeps its edge, stays still when it cannot be tapped or a child is pressed' do
      HeadlessChromium.ensure!(self)
      unless tools_ready?
        reason = 'esbuild / tailwindcss / playwright are not installed under spec/support'
        raise "#{reason} — #{HeadlessChromium::REQUIRE_ENV}=1 says this run installed them" if HeadlessChromium.required?

        skip reason
      end

      got = draw
      n = got['no-preference']
      expect(n['btn'][0]).to eq('0.95')
      expect(n['btn'][1]).to end_with('/ 0.8)') # the background faded to 0.8 of itself
      expect(n['plain'][0]).to eq('none')
      expect(n['off'][0]).to eq('none')
      expect(n['gated'][0]).to eq('none')
      expect(n['cardOwn'][0]).to eq('0.95')
      expect(n['cardKid'][0]).to eq('none')
      expect(n['btnEdge']).to eq('btn' => 2)
      expect(n['btnOutside']).to eq({})
      expect(n['restBefore']).to eq('none')
      expect(n['opaqueBtnEdge']).to eq('opaqueBtn' => 2)
      expect(n['opaqueViewEdge']).to eq('opaqueView' => 2)
      # pressed: a nil tap colour fades the View's own #33aa33 to 0.8; a set one is that colour at 0.8
      # (Tailwind's /80 is color-mix in oklab: the page computes the same mix for the expected value)
      expect(n['tapNil'][0]).to eq('0.95')
      expect(n['tapNil'][1]).to eq(n['fadedBase'])
      expect(n['tapSet'][1]).to eq(n['fadedTap'])
      expect(n['fadedBase']).not_to eq(n['fadedTap'])
      expect(n['tapNilRest'][1]).to eq('rgb(51, 170, 51)')
      r = got['reduce']
      expect(%w[none 1]).to include(r['btn'][0])
      expect(r['btn'][1]).to end_with('/ 0.8)')
      expect(%w[none 1]).to include(r['cardOwn'][0]) # a View too
      expect(r['cardOwn'][1]).to end_with('/ 0.8)')
    end
  end
end
