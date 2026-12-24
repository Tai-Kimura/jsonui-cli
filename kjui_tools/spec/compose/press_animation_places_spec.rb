# frozen_string_literal: true

require 'compose/compose_builder'
require 'compose/include_expander'
require 'compose/helpers/modifier_builder'
require 'core/tap_accessibility'
require 'json'
require 'set'
require 'tmpdir'
require 'fileutils'
require_relative '../support/kotlin_compiler'
require_relative '../support/compose_stub_universe'

# The press animation where the attributes are put (design
# 2026-12-24-button-press-animation): a moving part inside an onClick View that
# does not move, a clear View holding a coloured circle, a moving View as a
# Collection cell's root, a bound background with a bound tap gate, and a
# moving View in an included layout. The generated chain is the dynamic face's
# (KotlinJsonUI ModifierBuilder.pressedOrder), whose behaviour — the press, the
# shrink, one tap, a swipe that still scrolls — KotlinJsonUI's
# DynamicPressAnimationTest measures on the same scenes (a to e). Here: the
# stages are the dynamic face's, row for row (pressed_order below), and they compile.
RSpec.describe 'kjui press animation in the places it is put' do
  # The stages of a moving View, in order, as text. KotlinJsonUI's
  # DynamicPressAnimationTest (pressedOrder) holds the same table for the
  # dynamic face's chain, so either face changing alone turns one of the two
  # red. "clip+border" is one row: the generated code draws the border before
  # the clip, the dynamic face clips first — the order inside it is a separate
  # ticket (where the line is drawn), pinned on each side.
  pressed_order = %w[margins size testTag click shrink alpha shadow clip+border background ripple padding].freeze

  tap = JsonUIShared::TapAccessibility
  counters = %w[TextComponent TextFieldComponent TextViewComponent ButtonComponent ConstraintLayoutComponent]
  emit = lambda do |node, is_root: false|
    counters.each { |c| KjuiTools::Compose::Components.const_get(c).reset_counter! }
    KjuiTools::Compose::Helpers::FontSpecHelper.reset_counter!
    comp = JSON.parse(JSON.generate(node))
    tap.annotate!(comp)
    KjuiTools::Compose::ComposeBuilder.new.send(:generate_component, comp, 0, nil, is_root: is_root)
  end

  before { KjuiTools::Compose::Helpers::ModifierBuilder.view_press_default_override = false }
  after { KjuiTools::Compose::Helpers::ModifierBuilder.view_press_default_override = nil }

  # The pressed stages of each moving View in code, as compiled functions.
  def stages_of(code)
    code.scan(/\.then\(run \{ val pressSource.*?\}\)(?=\n|\s*$)/)
  end

  def compiles(chains, data_fields)
    functions = chains.map.with_index { |c, i| "fun chain#{i}(data: Data): Modifier = Modifier#{c}" }.join("\n")
    expect(<<~KOTLIN).to compile_as_kotlin
      #{ComposeStubUniverse.common_stages(functions)}
      class Data(#{data_fields})
      #{functions}
    KOTLIN
  end

  moving = { 'animation' => { 'type' => 'scale', 'scale' => 0.5, 'opacity' => 1 } }

  it 'puts every stage of a moving View in the row the table gives it' do
    code = emit.call({ 'type' => 'View', 'id' => 'v', 'width' => 100, 'height' => 60, 'topMargin' => 4, 'alpha' => 0.9,
                       'shadow' => { 'color' => '#000000', 'radius' => 4 }, 'cornerRadius' => 8, 'background' => '#0000FF',
                       'borderColor' => '#FF0000', 'borderWidth' => 2, 'padding' => 6, 'onClick' => '@{go}',
                       'animate' => true, 'child' => [] })
    marks = { 'margins' => '.padding(top = 4.dp)', 'size' => '.requiredWidth(100.dp)', 'testTag' => '.testTag("v")',
              'click' => '.clickable(interactionSource = pressSource', 'shrink' => '.jsonUIPressScale(press)',
              'alpha' => '.alpha(0.9f)', 'shadow' => '.dropShadow(', 'border' => '.border(', 'clip' => '.clip(',
              'background' => '.background(jsonUIPressedColor(', 'ripple' => '.indication(pressSource',
              'padding' => '.padding(6.dp)' }
    stages = marks.map { |stage, mark| [code.index(mark) || raise("#{mark} missing in:\n#{code}"), stage] }.sort.map(&:last)
    expect(stages.select { |s| %w[clip border].include?(s) }).to eq(%w[border clip]) # inside clip+border, this face
    rows = stages.map { |s| %w[clip border].include?(s) ? 'clip+border' : s }.chunk_while { |a, b| a == b }.map(&:first)
    expect(rows).to eq(pressed_order)
  end

  it 'a. moves the part alone inside an onClick View that does not move' do
    code = emit.call({ 'type' => 'View', 'id' => 'p', 'background' => '#00FF00', 'onClick' => '@{go}',
                       'child' => [{ 'type' => 'View', 'id' => 'c', 'background' => '#0000FF', 'onClick' => '@{child}',
                                     'child' => [] }.merge(moving),
                                   { 'type' => 'Button', 'id' => 'b', 'text' => 'Go', 'onClick' => '@{child}' }.merge(moving)] })
    # the parent: today's chain, its own click; the View part: the pressed stages; the Button part: its arguments
    parent = code[/\A.*?\) \{/m]
    expect(parent).not_to include('JsonUIPress')
    expect(parent).to include('.clickable { data.go?.invoke() }')
    expect(stages_of(code).size).to eq(1)
    expect(stages_of(code).first).to include('data.child?.invoke()')
    expect(code).to include('pressAnimation = JsonUIPressAnimation.Scale(scale = 0.5f, opacity = 1.0f, durationMillis = 100)')
    compiles(stages_of(code), 'val go: (() -> Unit)? = null, val child: (() -> Unit)? = null')
  end

  it 'b. moves a clear View holding a coloured circle, drawing no background of its own' do
    code = emit.call({ 'type' => 'View', 'id' => 'v', 'width' => 88, 'height' => 88, 'onClick' => '@{go}',
                       'child' => [{ 'type' => 'View', 'width' => 64, 'height' => 64, 'cornerRadius' => 32,
                                     'centerInParent' => true, 'background' => '#0000FF', 'child' => [] }] }.merge(moving))
    chain = stages_of(code)
    expect(chain.size).to eq(1)
    # the touch is the clear View's whole box (its click), and nothing is painted for it (as the dynamic face)
    expect(chain.first).to include('clickable(interactionSource = pressSource')
    expect(chain.first).not_to include('.background(')
    compiles(chain, 'val go: (() -> Unit)? = null')
  end

  it "c. moves a Collection cell's root View (the cell's own file)" do
    code = emit.call({ 'type' => 'View', 'width' => 'matchParent', 'height' => 80, 'background' => '#0000FF',
                       'onClick' => '@{go}', 'child' => [{ 'type' => 'Label', 'text' => '@{name}' }] }.merge(moving),
                     is_root: true)
    expect(code).to match(/modifier = modifier\b/) # the caller's modifier (the cell's slot) stays outside
    chain = stages_of(code)
    expect(chain.size).to eq(1)
    compiles(chain, 'val go: (() -> Unit)? = null')
  end

  it 'd. fades a bound background and keeps a bound gate on the click' do
    code = emit.call({ 'type' => 'View', 'id' => 'v', 'background' => '@{bg}', 'canTap' => '@{can}', 'onClick' => '@{go}',
                       'animation' => { 'type' => 'scale', 'scale' => 1, 'opacity' => 0.5 }, 'child' => [] })
    chain = stages_of(code)
    expect(chain.size).to eq(1)
    # the colour of the moment, faded while pressed; the source is pressed only while the gate is open
    expect(chain.first).to include('.background(jsonUIPressedColor(data.bg ?: Color.Unspecified, press))')
    expect(chain.first).to match(/Modifier\.then\(if \(\(data\.can \?: false\)\) Modifier\.clickable\(interactionSource = pressSource/)
    compiles(chain, 'val bg: Color? = null, val can: Boolean? = null, val go: (() -> Unit)? = null')
  end

  it "gates a Button's shut tap only where it writes animate or animation, as the dynamic face does" do
    button = ->(more) { { 'type' => 'Button', 'id' => 'b', 'text' => 'Go', 'onClick' => '@{go}' }.merge(more) }
    # Neither written: nothing is passed, whatever the gate — JsonUIButton follows Configuration.Button, so with
    # the default on it shrinks even while canTap is false (KotlinJsonUI DynamicPressAnimationTest
    # aButtonThatWritesNeitherFollowsTheDefaultWhateverItsGate: the dynamic face passes nothing either).
    [{}, { 'canTap' => false }, { 'canTap' => '@{ok}' }, { 'userInteractionEnabled' => false }].each do |gate|
      expect(emit.call(button.call(gate))).not_to match(/pressAnimate|pressAnimation|pressScaledModifier/), gate.inspect
    end
    # Written: a shut tap does not move (a literal: false; a binding: false while it is shut).
    expect(emit.call(button.call(moving.merge('canTap' => false)))).to include('pressAnimate = false')
    expect(emit.call(button.call(moving.merge('userInteractionEnabled' => false)))).to include('pressAnimate = false')
    expect(emit.call(button.call(moving.merge('canTap' => '@{ok}')))).to match(/pressAnimate = if \([^\n]*ok[^\n]*\) null else false/)
  end

  it 'd. leaves the background drawn, faded, while a bound tapBackground is nil' do
    code = emit.call({ 'type' => 'View', 'id' => 'v', 'background' => '#0000FF', 'tapBackground' => '@{t}',
                       'onClick' => '@{go}', 'child' => [] }.merge(moving))
    chain = stages_of(code).first
    # nil binds to Color.Unspecified, which drew nothing in the background's place
    expect(chain).to match(/if \(pressed\) \(data\.t \?: Color\.Unspecified\)\.takeOrElse \{ [^}]*0000FF[^}]* \} else /)
    compiles([chain], 'val t: Color? = null, val go: (() -> Unit)? = null')
    # a literal tapBackground is never Unspecified: drawn as written
    literal = stages_of(emit.call({ 'type' => 'View', 'id' => 'v', 'background' => '#0000FF', 'tapBackground' => '#FF0000',
                                    'onClick' => '@{go}', 'child' => [] }.merge(moving))).first
    expect(literal).not_to include('takeOrElse')
  end

  it 'keeps the standard order for a View whose animation is none, as the dynamic face resolves it to no motion' do
    still = emit.call({ 'type' => 'View', 'id' => 'v', 'background' => '#0000FF', 'tapBackground' => '#FF0000',
                        'onClick' => '@{go}', 'child' => [] })
    ['none', ' none ', { 'type' => 'none' }].each do |none|
      [{ 'animation' => none }, { 'animate' => true, 'animation' => none }].each do |more|
        code = emit.call({ 'type' => 'View', 'id' => 'v', 'background' => '#0000FF', 'tapBackground' => '#FF0000',
                           'onClick' => '@{go}', 'child' => [] }.merge(more))
        expect(code).to eq(still), more.inspect
      end
    end
    # a Button passes it on (JsonUIButton resolves it to no motion)
    expect(emit.call({ 'type' => 'Button', 'id' => 'b', 'text' => 'Go', 'onClick' => '@{go}', 'animation' => 'none' }))
      .to include('pressAnimation = JsonUIPressAnimation.None')
  end

  it 'writes a registered name as a Kotlin string, a $ in it no template' do
    view = emit.call({ 'type' => 'View', 'id' => 'v', 'onClick' => '@{go}', 'animation' => ' brand$x ', 'child' => [] })
    button = emit.call({ 'type' => 'Button', 'id' => 'b', 'text' => 'Go', 'onClick' => '@{go}', 'animation' => 'brand$x' })
    [view, button].each { |code| expect(code).to include('JsonUIPressAnimation.Named("brand\\$x")') }
    compiles(stages_of(view), 'val go: (() -> Unit)? = null')
  end

  it 'e. moves a View in an included layout as one written in place' do
    dir = Dir.mktmpdir('press_include')
    begin
      part = { 'type' => 'View', 'id' => 'v', 'width' => 100, 'height' => 60, 'background' => '#0000FF',
               'onClick' => '@{go}', 'child' => [] }.merge(moving)
      File.write(File.join(dir, 'press_part.json'), JSON.generate(part))
      tree = KjuiTools::Compose::IncludeExpander.process_includes(
        { 'type' => 'View', 'id' => 'w', 'child' => [{ 'include' => 'press_part' }] }, dir, nil, dir
      )
      included = emit.call(tree)
      in_place = emit.call({ 'type' => 'View', 'id' => 'w', 'child' => [part] })
      expect(stages_of(included)).to eq(stages_of(in_place))
      expect(stages_of(included).size).to eq(1)
      compiles(stages_of(included), 'val go: (() -> Unit)? = null')
    ensure
      FileUtils.rm_rf(dir)
    end
  end
end
