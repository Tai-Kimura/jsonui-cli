# frozen_string_literal: true

require 'compose/compose_builder'
require 'core/tap_accessibility'
require 'core/image_accessibility'
require 'json'
require_relative '../support/kotlin_compiler'
require_relative '../support/compose_stub_universe'

# The common stages — attribute_definitions.json `common`: id (testTag),
# margins, width/height, offsetX/Y, alpha, shadow, background, cornerRadius,
# borderColor/borderWidth, onClick, enabled, userInteractionEnabled, paddings —
# reach the Compose emission of every type kjui draws. Ruling (a) of
# docs/bugs/kjui-dynamic-components-that-skip-the-common-modifiers.md: the SSoT
# declares them on `common`, so they apply to every type.
#
# RANGE is that ticket's final range: the 96 (type, stage) cells kjui_tools at
# 24f7fad0 dropped, as measured by
# docs/bugs/fixtures/kjui-stage-family/kstage_codegen.rb (md5 5bd0e815…) and
# tabled by family_table.py there. BASE and STAGES are that script's nodes and
# attributes, so a cell here and a row there name the same emission.
#
# A cell holds when the stage's own modifier, spelled with the stage's values,
# occurs MORE often with the stage than without it. "The emission changed" is
# not enough — a background alone changes it, which is why cornerRadius is
# judged against the background stage and enabled against the clickable
# stage, as the script judges them. Margins are judged by position: the outer
# spacing sits before (outside) the size, or it pads the inside of it — two
# of the 96 cells (CircleImage, SafeAreaView) emitted them, inside.
RSpec.describe 'kjui codegen: the common stages reach every type it draws' do
  base = {
    'TextField' => { 'text' => '@{t}' }, 'Button' => { 'text' => 't', 'onClick' => '@{onOther}' },
    'Image' => { 'srcName' => 'ic_star_filled' }, 'NetworkImage' => { 'url' => 'https://example.invalid/x.png' },
    'CircleImage' => { 'srcName' => 'ic_star_filled' }, 'Switch' => {}, 'CheckBox' => {},
    'Radio' => { 'text' => 'r' }, 'Slider' => {}, 'Progress' => {}, 'Indicator' => {},
    'SelectBox' => { 'items' => %w[a b] }, 'Segment' => { 'items' => %w[a b] }, 'Toggle' => {},
    'ScrollView' => { 'child' => [{ 'type' => 'Label', 'text' => 'c' }] },
    'SafeAreaView' => { 'child' => [{ 'type' => 'Label', 'text' => 'c' }] },
    'Collection' => { 'items' => [] }, 'WebView' => { 'url' => 'about:blank' }, 'Web' => { 'url' => 'about:blank' },
    'TabView' => { 'tabs' => [{ 'title' => 'a' }, { 'title' => 'b' }] }, 'Embed' => { 'screen' => 'missing' },
    'GradientView' => { 'gradient' => ['#FF0000', '#0000FF'] }, 'Blur' => {}, 'IconLabel' => { 'text' => 't' },
    'TextView' => { 'text' => '@{t}' }, 'CircleView' => {}
  }

  stages = {
    'testTag' => { 'id' => 'n' }, 'margins' => { 'margins' => [7, 7, 7, 7] }, 'size' => { 'width' => 111, 'height' => 53 },
    'offset' => { 'offsetX' => 3, 'offsetY' => 3 }, 'alpha' => { 'alpha' => 0.5 },
    'shadow' => { 'shadow' => '#000000|0|2|0.5|4' }, 'background' => { 'background' => '#3366CC' },
    'cornerRadius' => { 'background' => '#3366CC', 'cornerRadius' => 6 },
    'border' => { 'borderColor' => '#FF0000', 'borderWidth' => 2 }, 'clickable' => { 'onClick' => '@{onTap}' },
    'enabled' => { 'onClick' => '@{onTap}', 'enabled' => false },
    'userInteraction' => { 'userInteractionEnabled' => false }, 'padding' => { 'paddings' => [5, 5, 5, 5] }
  }
  against = { 'cornerRadius' => 'background', 'enabled' => 'clickable' }
  # A control's `enabled` is its own parameter (and `disabled()` on the node
  # that carries the tag, where that is a wrapper); a container's is the
  # clickable's `enabled` and `disabled()`.
  enabled_markers = { 'Radio' => [/\benabled = false[,)\n]/, '.semantics { disabled() }'] }
  # A type that draws a stage in a shape of its own: CircleView's border is
  # a circle, as KotlinJsonUI Dynamic draws it.
  own_markers = {
    'CircleView' => { 'border' => ['.border(2.dp, Color(android.graphics.Color.parseColor("#FF0000")), CircleShape)'] },
    # A Segment's border follows its capsule track (2026-11-16; segment_component_spec).
    'Segment' => { 'border' => ['.border(2.dp, Color(android.graphics.Color.parseColor("#FF0000")), CircleShape)'],
                   'shadow' => ['.dropShadow(shape = CircleShape',
                                'shadow = Shadow(radius = 4.0.dp, color = Color(android.graphics.Color.parseColor("#000000")), ' \
                                'offset = DpOffset(0.0.dp, 2.0.dp), alpha = 0.5f))'] }
  }

  blocker = 'awaitPointerEvent(PointerEventPass.Initial).changes.forEach { it.consume() }'
  # Each stage's own modifier with the stage's own values. Every one must
  # occur more often with the stage than in what it is judged against.
  markers = {
    'testTag' => ['.testTag("n")'],
    'margins' => ['.padding(top = 7.dp, end = 7.dp, bottom = 7.dp, start = 7.dp)'],
    'size' => ['.requiredWidth(111.dp)', '.requiredHeight(53.dp)'],
    'offset' => ['.absoluteOffset(x = 3.dp, y = 3.dp)'],
    'alpha' => ['.alpha(0.5f)'],
    'shadow' => ['.dropShadow(shape = ',
                 'shadow = Shadow(radius = 4.0.dp, color = Color(android.graphics.Color.parseColor("#000000")), ' \
                 'offset = DpOffset(0.0.dp, 2.0.dp), alpha = 0.5f))'],
    'background' => ['.background(Color(android.graphics.Color.parseColor("#3366CC")))'],
    'cornerRadius' => ['.clip(RoundedCornerShape(6.dp))'],
    'border' => ['.border(2.dp, Color(android.graphics.Color.parseColor("#FF0000")), RectangleShape)'],
    # The declared handler's call. Where it sits — an outer `.clickable` on a
    # container, the control's own operation on a control — is
    # controls_call_onclick_from_their_operation_spec.rb's.
    'clickable' => [/data\.onTap\?\.invoke\(\)/],
    'enabled' => [/\.clickable\(enabled = false[,)]/, '.semantics { disabled() }'],
    'userInteraction' => [blocker],
    'padding' => ['.padding(top = 5.dp, end = 5.dp, bottom = 5.dp, start = 5.dp)']
  }

  all_but_ui = %w[testTag margins size offset alpha shadow background cornerRadius border clickable enabled padding]
  range = {
    'TextField' => %w[shadow], 'Button' => %w[shadow],
    'Image' => %w[shadow background cornerRadius border], 'NetworkImage' => %w[shadow],
    'CircleImage' => %w[margins size shadow cornerRadius],
    'Switch' => %w[size shadow background cornerRadius border clickable],
    'CheckBox' => %w[size shadow background cornerRadius border clickable],
    'Radio' => %w[testTag size offset alpha shadow background cornerRadius border clickable enabled userInteraction padding],
    'Slider' => %w[shadow background cornerRadius border], 'Progress' => %w[shadow background cornerRadius border],
    'Indicator' => %w[size shadow background cornerRadius border], 'SelectBox' => %w[shadow],
    # A Segment reads no cornerRadius (the requester's ruling 2026-11-16): segment_component_spec.
    'Segment' => %w[shadow border clickable],
    'Toggle' => %w[size shadow background cornerRadius border clickable],
    'ScrollView' => %w[shadow], 'SafeAreaView' => %w[margins alpha shadow clickable enabled], 'Collection' => %w[shadow],
    'WebView' => %w[shadow border], 'Web' => %w[shadow cornerRadius],
    'TabView' => all_but_ui,
    'Embed' => %w[alpha shadow background cornerRadius border clickable enabled],
    'GradientView' => %w[shadow background border], 'Blur' => %w[shadow border], 'IconLabel' => %w[shadow],
    'TextView' => %w[shadow]
  }

  # The other emitters of the same types — the table's node reaches one
  # branch each, and every branch of a type draws that type.
  variants = {
    'Switch with a label' => { 'type' => 'Switch', 'label' => 'L' },
    'Toggle with a label' => { 'type' => 'Toggle', 'label' => 'L' },
    'CheckBox with a label' => { 'type' => 'CheckBox', 'label' => 'L' },
    'CheckBox with icons' => { 'type' => 'CheckBox', 'src' => 'ic_a', 'selectedIcon' => 'ic_b' },
    'Radio items' => { 'type' => 'Radio', 'items' => %w[a b] },
    'Collection flow' => { 'type' => 'Collection', 'items' => [], 'layout' => 'flow' },
    'Collection paging' => { 'type' => 'Collection', 'items' => '@{list}', 'layout' => 'horizontal', 'paging' => true },
    'Collection lazy none' => { 'type' => 'Collection', 'items' => [], 'lazy' => 'none' },
    'Collection lazy none horizontal' => { 'type' => 'Collection', 'items' => [], 'lazy' => 'none', 'layout' => 'horizontal' },
    'Collection sections' => { 'type' => 'Collection', 'sections' => [{ 'cell' => 'item_cell' }] },
    'SafeAreaView with constraints' => {
      'type' => 'SafeAreaView',
      'child' => [{ 'type' => 'Label', 'id' => 'a', 'text' => 'c' }, { 'type' => 'Label', 'text' => 'd', 'alignTopOfView' => 'a' }]
    },
    'TextField with margins' => { 'type' => 'TextField', 'text' => '@{t}', 'margins' => [1, 1, 1, 1] },
    'TextView with margins' => { 'type' => 'TextView', 'text' => '@{t}', 'margins' => [1, 1, 1, 1] }
  }

  emit = lambda do |node|
    comp = JSON.parse(JSON.generate(node))
    JsonUIShared::ImageAccessibility.annotate!(comp, source_path: 'p.json')
    JsonUIShared::TapAccessibility.annotate!(comp)
    KjuiTools::Compose::ComposeBuilder.new.send(:generate_component, comp, 0).to_s
  end
  count = ->(code, marker) { code.scan(marker).size }

  it 'holds the 95 cells of the final range, over 25 types' do
    expect(range.size).to eq(25)
    expect(range.values.sum(&:size)).to eq(95)
    expect(range.values.flatten - stages.keys).to be_empty
  end

  size_at = ->(code) { code.index(/\.requiredWidth\(111\.dp\)|\.requiredHeight\(53\.dp\)|\.size\(111\.dp/) }

  # One example per cell: the red one names the type and the stage. Margins
  # are declared with the size and must come out before it.
  cell_arm = lambda do |label, node, stage|
    it "#{label} emits #{stage}" do
      subject = stage == 'margins' ? node.merge(stages['size']) : node
      with = emit.call(subject.merge(stages[stage]))
      ref = emit.call(against[stage] ? subject.merge(stages[against[stage]]) : subject)
      if stage == 'margins'
        margin_at = with.index(markers['margins'].first)
        expect(margin_at).not_to be_nil, "#{label}: no margins\n#{with}"
        expect(size_at.call(with)).not_to be_nil, "#{label}: no size\n#{with}"
        expect(margin_at).to be < size_at.call(with), "#{label}: the margins sit inside the size\n#{with}"
      end
      stage_markers = own_markers.dig(node['type'], stage) ||
                      (stage == 'enabled' ? enabled_markers.fetch(node['type'], markers['enabled']) : markers[stage])
      stage_markers.each do |marker|
        expect(count.call(with, marker)).to be > count.call(ref, marker),
                                            "#{label} #{stage}: #{marker.inspect} occurs " \
                                            "#{count.call(with, marker)} times with the stage, " \
                                            "#{count.call(ref, marker)} without\n#{with}"
      end
    end
  end

  range.each do |type, cells|
    cells.each { |stage| cell_arm.call(type, { 'type' => type }.merge(base[type]), stage) }
  end

  variants.each do |label, node|
    range[node['type']].each { |stage| cell_arm.call(label, node, stage) }
  end

  # CircleView, which the codegen draws from 1.9.0 (it emitted a TODO
  # before): every stage, as a type with no measured range of its own.
  stages.each_key { |stage| cell_arm.call('CircleView', { 'type' => 'CircleView' }, stage) }

  # ... in the order KotlinJsonUI Dynamic applies them
  # (DynamicCircleViewComponent): margins → size → offset → testTag → alpha →
  # shadow(circle) → clip(circle) → clip(cornerRadius) → border(circle) →
  # background → clickable → padding. Judged by position in one emission
  # that carries every stage.
  it 'draws CircleView stages in the order KotlinJsonUI Dynamic applies them' do
    every = stages.reject { |name, _| %w[enabled userInteraction].include?(name) }.values.reduce({}) { |acc, attrs| acc.merge(attrs) }
    code = emit.call({ 'type' => 'CircleView' }.merge(every))
    order = [
      ['margins', markers['margins'].first], ['size', '.requiredWidth(111.dp)'],
      ['offset', markers['offset'].first], ['testTag', '.testTag("n")'], ['alpha', markers['alpha'].first], ['shadow', '.dropShadow(shape = CircleShape'],
      ['clip(circle)', '.clip(CircleShape)'], ['clip(cornerRadius)', markers['cornerRadius'].first],
      ['border(circle)', '.border(2.dp, Color(android.graphics.Color.parseColor("#FF0000")), CircleShape)'],
      ['background', markers['background'].first], ['clickable', '.clickable'], ['padding', markers['padding'].first]
    ]
    positions = order.map { |name, marker| [name, code.index(marker)] }
    expect(positions.select { |_, at| at.nil? }.map(&:first)).to eq([]), code
    expect(positions.sort_by(&:last).map(&:first)).to eq(order.map(&:first)), code
  end

  # Margins are the outer spacing on every type that draws both: before the
  # size, never inside it (the two INSIDE cells above, and no other).
  it 'puts the margins outside the size on every type and branch' do
    nodes = base.map { |type, extra| [type, { 'type' => type }.merge(extra)] } + variants.to_a
    inside = nodes.map do |label, node|
      code = emit.call(node.merge(stages['size'], stages['margins']))
      margin_at = code.index(markers['margins'].first)
      [label, margin_at, size_at.call(code)]
    end
    expect(inside.select { |_, m, z| m.nil? || z.nil? }.map(&:first)).to be_empty
    expect(inside.reject { |_, m, z| m < z }.map(&:first)).to be_empty
  end

  # SafeAreaView's background and click cover the whole node: both before
  # the system-bar padding (after it they would stop at the insets), as the
  # dynamic component orders them — on both of its helpers.
  it 'puts SafeAreaView background and click before the system-bar padding' do
    [base['SafeAreaView'], variants['SafeAreaView with constraints'].reject { |k, _| k == 'type' }].each do |extra|
      code = emit.call({ 'type' => 'SafeAreaView' }.merge(extra, stages['background'], stages['clickable']))
      bars = code.index('windowInsetsPadding(WindowInsets.systemBars')
      expect(bars).not_to be_nil, code
      expect(code.index('.background(Color(')).to be < bars
      expect(code.index('.clickable')).to be < bars
    end
  end

  # tapBackground is the background while pressed, on every node with a tap
  # (onClick) and on a Button (jsonui-cli 1.9.0). It was read only as the
  # colour `highlighted` swaps in (`tapBackground ?: highlightBackground`), so a
  # node without `highlighted` never drew it. Now a type with a click draws it
  # in its background slot (ModifierBuilder.background_stage), the press
  # watched by a pointerInput that consumes nothing. A Button draws its own
  # (ButtonComponent); a control and a text field have no tap. Web is left out:
  # its page covers its background.
  describe 'tapBackground' do
    pressed_red = 'if (isPressed) Color(android.graphics.Color.parseColor("#FF0000"))'
    label = [{ 'type' => 'Label', 'text' => 'c' }]
    tappable = {
      'View' => { 'child' => label }, 'Label' => { 'text' => 'x' }, 'Image' => base['Image'],
      'NetworkImage' => base['NetworkImage'], 'CircleImage' => base['CircleImage'], 'Progress' => {}, 'Indicator' => {},
      'ScrollView' => base['ScrollView'], 'SafeAreaView' => base['SafeAreaView'], 'Collection' => base['Collection'],
      'TabView' => base['TabView'], 'Embed' => base['Embed'], 'GradientView' => base['GradientView'], 'Blur' => {},
      'IconLabel' => base['IconLabel']
    }
    no_tap = %w[Button Switch CheckBox Radio Slider SelectBox Segment Toggle TextField TextView]

    # In the type's own background slot — before the click on most, after it
    # on a Blur, whose scrim follows its click. The watch consumes nothing, so
    # the order does not decide what the click or a scroll sees.
    it 'is the pressed background of every type with a click' do
      tappable.each do |type, extra|
        code = emit.call({ 'type' => type, 'onClick' => '@{onTap}', 'tapBackground' => '#FF0000' }.merge(extra))
        expect(code).to include(pressed_red), "#{type}: #{code}"
        expect(code).to include('awaitFirstDown(requireUnconsumed = false)'), type
      end
    end

    it 'is drawn on no node without a click, under canTap false, disabled, nor on a Button, a control or a text field' do
      tappable.each do |type, extra|
        [{}, { 'onClick' => '@{onTap}', 'canTap' => false }, { 'onClick' => '@{onTap}', 'enabled' => false }].each do |gate|
          code = emit.call({ 'type' => type, 'tapBackground' => '#FF0000' }.merge(extra, gate))
          expect(code).not_to include('isPressed'), "#{type} #{gate}"
        end
      end
      no_tap.each do |type|
        code = emit.call({ 'type' => type, 'onClick' => '@{onTap}', 'tapBackground' => '#FF0000' }.merge(base[type] || {}))
        expect(code).not_to include('isPressed'), type
      end
    end

    it 'holds the press to the gates of the click' do
      code = emit.call('type' => 'Label', 'text' => 'x', 'onClick' => '@{onTap}', 'canTap' => '@{gate}',
                       'tapBackground' => '#FF0000')
      expect(code).to include('if (isPressed && (data.gate ?: false)) Color(')
    end

    # highlighted swaps in highlightBackground; tapBackground is not that
    # colour. Pressed, it replaces whichever background the View has.
    it 'is not the colour `highlighted` swaps in' do
      rest = emit.call('type' => 'View', 'highlighted' => true, 'background' => '#0000FF', 'tapBackground' => '#FF0000',
                       'child' => label)
      expect(rest).not_to include('#FF0000')
      both = emit.call('type' => 'View', 'onClick' => '@{onTap}', 'highlighted' => '@{h}', 'highlightBackground' => '#00FF00',
                       'tapBackground' => '#FF0000', 'child' => label)
      expect(both).to include("#{pressed_red} else if (data.h) Color(android.graphics.Color.parseColor(\"#00FF00\"))")
    end
  end

  # A shadow inside a clip is cut away with it: the shadow sits outside every
  # clip of the chain (CircleImage's circle, and the corner clip).
  it 'puts every shadow outside the clips' do
    range.select { |_, cells| cells.include?('shadow') }.each_key do |type|
      code = emit.call({ 'type' => type }.merge(base[type]).merge(stages['shadow'], stages['cornerRadius']))
      shadow = code.index('.dropShadow(')
      clip = code.index('.clip(')
      expect(shadow).not_to be_nil, type
      expect(shadow).to be < clip, "#{type}: the shadow follows a clip\n#{code}" if clip
    end
  end

  # The outline of a shadow is the shape the component draws, where that is
  # not the node's own box: CircleImage is clipped to a circle; Button,
  # TextField / TextView (CustomTextField) and SelectBox draw a shape of their
  # own when no cornerRadius is declared — Button its `shape =` argument and
  # CustomTextField `shape ?: RoundedCornerShape(0.dp)`, both square (the
  # requester's ruling 2026-11-15, ticket jui-button-default-corner-radius-
  # differs); SelectBox `cornerRadius: Number = 8` (KotlinJsonUI 2.68.0). With
  # cornerRadius declared, the drawn shape is the declared one.
  outlines = {
    'CircleImage' => %w[CircleShape CircleShape],
    'Button' => ['RoundedCornerShape(0.dp)', 'RoundedCornerShape(6.dp)'],
    'TextField' => ['RoundedCornerShape(0.dp)', 'RoundedCornerShape(6.dp)'],
    'TextView' => ['RoundedCornerShape(0.dp)', 'RoundedCornerShape(6.dp)'],
    'SelectBox' => ['RoundedCornerShape(8.dp)', 'RoundedCornerShape(6.dp)']
  }
  # Where the emit names the drawn shape itself, it is the same one.
  drawn = {
    'Button' => ['shape = RoundedCornerShape(0.dp)', 'shape = RoundedCornerShape(6.dp)'],
    'TextField' => [nil, 'shape = RoundedCornerShape(6.dp)'], 'TextView' => [nil, 'shape = RoundedCornerShape(6.dp)'],
    'SelectBox' => [nil, 'cornerRadius = 6,'], 'CircleImage' => ['.clip(CircleShape)', '.clip(CircleShape)']
  }
  outlines.each do |type, (plain, rounded)|
    [[plain, {}, 0], [rounded, { 'cornerRadius' => 6 }, 1]].each do |shape, radius, i|
      it "#{type} casts its shadow in #{shape}#{radius.empty? ? '' : ' (cornerRadius 6)'}" do
        code = emit.call({ 'type' => type }.merge(base[type], stages['shadow'], radius))
        expect(code).to include(".dropShadow(shape = #{shape}, ")
        expect(code).to include(drawn[type][i]) if drawn[type][i]
      end
    end
  end

  # Under every gate at once, each gate is emitted once. A container that
  # emits the blocker ahead of its margins takes `disabled()` once, and its
  # click once under `enabled: false` alone; `userInteractionEnabled: false`
  # takes the click away, as canTap false does (the tap rule,
  # shared/core/tap_accessibility.rb). A control carries no outer click (its
  # onClick is called from its own operation) and `disabled()` only where a
  # wrapper carries the tag: the Segment's TabRow and the Radio's Row /
  # Column; the bare Switch, Toggle and CheckBox carry `enabled` on the
  # tagged node.
  gated = {
    'Switch' => [0, 0], 'Toggle' => [0, 0], 'CheckBox' => [0, 0], 'Segment' => [0, 1], 'Radio' => [0, 1],
    'TabView' => [0, 1], 'Embed' => [0, 1], 'SafeAreaView' => [0, 1]
  }
  gated.each do |type, (clicks, disabled)|
    it "#{type} carries #{clicks} outer click, one blocker and #{disabled} disabled() under every gate" do
      code = emit.call({ 'type' => type }.merge(base[type], stages['clickable'], stages['userInteraction'],
                                                 'enabled' => false))
      expect(count.call(code, /\.clickable\b[^{]*\{ data\.onTap/)).to eq(clicks)
      expect(count.call(code, blocker)).to eq(1)
      expect(count.call(code, 'disabled()')).to eq(disabled)
    end
  end

  %w[TabView Embed SafeAreaView].each do |type|
    it "#{type} carries 1 outer click and 1 disabled() under enabled false alone" do
      code = emit.call({ 'type' => type }.merge(base[type], stages['clickable'], 'enabled' => false))
      expect(count.call(code, /\.clickable\b[^{]*\{ data\.onTap/)).to eq(1)
      expect(count.call(code, 'disabled()')).to eq(1)
    end
  end

  %w[Switch Toggle CheckBox Segment].each do |type|
    it "#{type} under enabled false alone keeps it on the control's parameter" do
      code = emit.call({ 'type' => type }.merge(base[type], 'enabled' => false))
      expect(code).to include('enabled = false')
      expect(code).not_to include('.clickable')
      # the Segment's tag is on its TabRow, a wrapper of the tabs
      expect(count.call(code, 'disabled()')).to eq(type == 'Segment' ? 1 : 0)
    end
  end

  # The stubs of the compile arm below live in the same file as the emit, so
  # they cannot see a missing import — and imports come only from the keys a
  # builder registers (ImportManager.update_imports). Each type is built on
  # its own through build_file, as a project builds it, and every symbol the
  # stages emit must be imported in its generated file: explicitly, or by
  # the wildcard of its package (the import map names the package). One
  # component's import cannot cover another's here. Measured: at 120b1f40
  # the shadow's RoundedCornerShape was unimported on TextField, TextView and
  # SelectBox (with and without cornerRadius on SelectBox).
  describe 'the generated file of each type' do
    let(:temp_dir) { Dir.mktmpdir('common_stages_imports') }
    let(:layouts_dir) { File.join(temp_dir, 'src/main/assets/Layouts') }
    let(:view_dir) { File.join(temp_dir, 'src/main/kotlin/com/example/app/views') }
    let(:config) do
      { 'source_directory' => 'src/main', 'layouts_directory' => 'assets/Layouts',
        'view_directory' => 'kotlin/com/example/app/views', 'package_name' => 'com.example.app',
        'project_path' => temp_dir }
    end

    before do
      FileUtils.mkdir_p(layouts_dir)
      FileUtils.mkdir_p(view_dir)
      allow(KjuiTools::Core::ConfigManager).to receive(:load_config).and_return(config)
      allow(KjuiTools::Core::ProjectFinder).to receive(:get_full_source_path).and_return(temp_dir)
      allow(KjuiTools::Core::ProjectFinder).to receive(:get_package_name).and_return('com.example.app')
      allow(Dir).to receive(:pwd).and_return(temp_dir)
    end

    after { FileUtils.rm_rf(temp_dir) }

    it 'imports every symbol the stages emit' do
      File.write(File.join(layouts_dir, 'missing.json'), JSON.generate('type' => 'View'))
      every = stages.reject { |name, _| name == 'cornerRadius' }.values.reduce({}) { |acc, attrs| acc.merge(attrs) }
      map = KjuiTools::Compose::Helpers::ImportManager.get_imports_map.values.flatten.map { |l| l.sub('import ', '') }
      layout_pkg = 'androidx.compose.foundation.layout'
      symbols = {
        'RoundedCornerShape' => /\bRoundedCornerShape\(/, 'CircleShape' => /\bCircleShape\b/, 'RectangleShape' => /\bRectangleShape\b/,
        'clip' => /\.clip\(/, 'dropShadow' => /\.dropShadow\(/, 'Shadow' => /\bShadow\(/, 'DpOffset' => /\bDpOffset\(/,
        'border' => /\.border\(/, 'background' => /\.background\(/, 'clickable' => /\.clickable\b/,
        'disabled' => /\bdisabled\(\)/, 'semantics' => /\.semantics \{/, 'absoluteOffset' => /\.absoluteOffset\(/,
        'alpha' => /\.alpha\(/, 'pointerInput' => /\.pointerInput\(/, 'PointerEventPass' => /\bPointerEventPass\./,
        'requiredWidth' => /\.requiredWidth\(/, 'requiredHeight' => /\.requiredHeight\(/
      }
      built = 0
      missing = []
      base.each do |type, extra|
        [{}, { 'cornerRadius' => 6 }].each do |radius|
          name = "imp_#{type.downcase}#{radius.empty? ? '' : '_rounded'}"
          node = { 'type' => type }.merge(extra, every, radius)
          File.write(File.join(layouts_dir, "#{name}.json"), JSON.generate(
            'type' => 'View', 'child' => [node],
            'data' => [{ 'name' => 'onTap', 'class' => '() -> Unit' }, { 'name' => 't', 'class' => 'String' }]
          ))
          expect { KjuiTools::Compose::ComposeBuilder.new.build_file(File.join(layouts_dir, "#{name}.json")) }
            .to output(/./).to_stdout
          file = Dir.glob(File.join(view_dir, '**', '*GeneratedView.kt'))
                    .find { |f| File.basename(f).downcase == "#{name.delete('_')}generatedview.kt" }
          expect(file).not_to be_nil, name
          built += 1
          source = File.read(file)
          imports = source.scan(/^import (\S+)/).flatten
          body = source.lines.reject { |l| l.start_with?('import ') }.join
          symbols.each do |symbol, use|
            next unless body.match?(use)

            names = map.select { |l| l.end_with?(".#{symbol}") }
            names << "#{layout_pkg}.#{symbol}" if symbol.start_with?('required')
            imported = imports.any? do |i|
              i.end_with?(".#{symbol}") || (i.end_with?('.*') && names.any? { |n| n.start_with?(i.chomp('*')) })
            end
            missing << "#{type}#{radius.empty? ? '' : ' (cornerRadius)'}: #{symbol}" unless imported
          end
        end
      end
      expect(built).to eq(base.size * 2)
      expect(missing).to be_empty, "used and not imported:\n#{missing.join("\n")}"
    end
  end

  # flowAlignment places each flow row's cells: the alignment of the rows'
  # spacedBy, none for leading (the default). It was read into a variable
  # nothing used, so every value drew leading. (Compiled with the flow routes
  # of collection_cell_first_frame_spec.rb.)
  it 'draws a flow row at the declared alignment' do
    { 'leading' => nil, 'center' => 'Alignment.CenterHorizontally', 'trailing' => 'Alignment.End', 'end' => 'Alignment.End' }
      .each do |value, alignment|
        code = emit.call({ 'type' => 'Collection', 'items' => [], 'layout' => 'flow', 'flowAlignment' => value })
        arrangement = code[/horizontalArrangement = Arrangement\.spacedBy\([^\n]*\)/]
        expect(arrangement).not_to be_nil, code
        if alignment
          expect(arrangement).to include(", #{alignment})"), "#{value}: #{arrangement}"
        else
          expect(arrangement).not_to include('Alignment.'), "#{value}: #{arrangement}"
        end
      end
  end

  # The emits, whole, with every stage declared at once, type-check against
  # Compose's names and types (spec/support/compose_stub_universe.rb
  # `common_stages`). ⚠️ Against stubs: this says "well-typed Kotlin", not
  # "valid Compose" (see emitted_kotlin_reaches_a_compiler_spec.rb).
  it 'compiles every type with every stage declared' do
    every = stages.values.reduce({}) { |acc, attrs| acc.merge(attrs) }
    compiled = base.map { |type, extra| [type, { 'type' => type }.merge(extra)] }.to_h
    compiled.merge!(variants.slice('Switch with a label', 'CheckBox with a label', 'CheckBox with icons',
                                   'Radio items'))
    # the pressed background (tapBackground on a type with a click, which the
    # `enabled: false` and `userInteractionEnabled: false` stages would take
    # away), gated
    compiled['View with a pressed colour'] = { 'type' => 'View', 'tapBackground' => '#FF0000', 'canTap' => '@{gate}',
                                               'child' => [{ 'type' => 'Label', 'text' => 'c' }],
                                               '-' => %w[enabled userInteractionEnabled] }
    compiled['CircleImage with a pressed colour'] = { 'type' => 'CircleImage', 'srcName' => 'ic_star_filled',
                                                      'tapBackground' => '#FF0000', '-' => %w[enabled userInteractionEnabled] }
    compiled['Blur with a pressed colour'] = { 'type' => 'Blur', 'tapBackground' => '#FF0000',
                                               '-' => %w[enabled userInteractionEnabled] }
    # the TextField / TextView bases reach their margins branch with every
    # stage; these reach the other one
    compiled['TextField without margins'] = { 'type' => 'TextField', 'text' => '@{t}', '-' => %w[margins] }
    compiled['TextView without margins'] = { 'type' => 'TextView', 'text' => '@{t}', '-' => %w[margins] }
    # autoFocus (2.3.22): the id's requester asked on appear, and one named
    # by position for a field with no id
    compiled['TextField with autoFocus'] = { 'type' => 'TextField', 'text' => '@{t}', 'autoFocus' => true }
    compiled['TextField with autoFocus and no id'] = { 'type' => 'TextField', 'text' => '@{t}', 'autoFocus' => true, '-' => %w[id] }
    compiled['TextView with autoFocus'] = { 'type' => 'TextView', 'text' => '@{t}', 'autoFocus' => true }
    compiled['TextView with autoFocus and no id'] = { 'type' => 'TextView', 'text' => '@{t}', 'autoFocus' => true, '-' => %w[id] }
    functions = compiled.map.with_index do |(label, node), i|
      drop = node['-'] || []
      attrs = node.reject { |k, _| k == '-' }.merge(every).reject { |k, _| drop.include?(k) }
      "// #{label}\nfun emitted#{i}(data: Data, viewModel: ViewModel) {\n#{emit.call(attrs)}\n}"
    end
    emitted = functions.join("\n\n")
    expect(emitted.scan('.dropShadow(').size).to be >= compiled.size
    expect(emitted.scan('isPressed = true').size).to be >= 3
    expect(emitted.scan('LaunchedEffect(Unit) { focusRequester_').size).to eq(4)
    expect(<<~KOTLIN).to compile_as_kotlin
      #{ComposeStubUniverse.common_stages(emitted)}
      class Data(
          val onTap: (() -> Unit)? = null, val onOther: (() -> Unit)? = null,
          val t: String = "", val nIsFocused: Boolean = false,
          val sel: String = "", val selectedRadiogroup: String = "", val gate: Boolean? = null
      )
      class DataFlow { val value = Data(); suspend fun first(predicate: (Data) -> Boolean): Data = value }
      class ViewModel { val data = DataFlow(); fun updateData(values: Map<String, Any?>) {} }
      #{emitted}
    KOTLIN
  end
end
