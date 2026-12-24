# frozen_string_literal: true

require 'set'
require_relative '../../../lib/compose/components/container_component'
require_relative '../../support/compose_stub_universe'
require_relative '../../support/kotlin_compiler'

# The press animation on an onClick View (animate / animation; KotlinJsonUI
# JsonUIPress, the dynamic face's ModifierBuilder.pressedOrder, 706fad9 and
# 3d60808). A View that moves takes the pressed order —
#
#   margins → size → offset → testTag → clickable (long press, pan, pinch, disabled, blocker) → shrink →
#   alpha → shadow → clip → background (× opacity, tapBackground in its place while pressed) → border → ripple →
#   padding
#
# with one interaction source for the click, the shrink, the fade, the tap
# colour and the ripple, on the plain path and on the one a View with
# relatively placed children takes (ConstraintLayout). A View that writes
# neither, cannot be tapped by a literal, or is disabled is generated as before.
RSpec.describe KjuiTools::Compose::Components::ContainerComponent do
  def emit(extra, imports = Set.new)
    json = { 'type' => 'View', 'id' => 'card', 'onClick' => '@{go}', 'child' => [{ 'type' => 'Label', 'text' => 'x' }] }
    described_class.generate(json.merge(extra), 0, imports)[:code]
  end

  let(:relative_children) do
    [{ 'type' => 'Label', 'id' => 'a', 'text' => 'A' }, { 'type' => 'Label', 'id' => 'b', 'text' => 'B', 'alignTopView' => 'a' }]
  end

  before { KjuiTools::Compose::Helpers::ModifierBuilder.view_press_default_override = false }
  after { KjuiTools::Compose::Helpers::ModifierBuilder.view_press_default_override = nil }

  def stage_order(code, names)
    names.map { |n| code.index(n) || raise("#{n} missing in:\n#{code}") }
  end

  it 'generates a View that writes neither, or cannot move, as before' do
    plain = emit('background' => '#eeeeee', 'tapBackground' => '#cccccc')
    expect(plain).not_to include('JsonUIPress')
    [{ 'animate' => false }, { 'canTap' => false }, { 'userInteractionEnabled' => false }, { 'enabled' => false },
     { 'onClick' => nil }].each do |extra|
      expect(emit({ 'animate' => true, 'background' => '#eeeeee' }.merge(extra).merge(extra.key?('animate') ? extra : {})))
        .not_to include('JsonUIPress'), extra.inspect
    end
  end

  it 'puts a moving View in the pressed order, one source for every stage' do
    code = emit('animate' => true, 'background' => '#eeeeee', 'tapBackground' => '#cccccc', 'cornerRadius' => 8,
                'opacity' => 0.9, 'shadow' => '#000000|0|2|0.3|4', 'padding' => 12, 'margins' => [4, 4, 4, 4])
    order = stage_order(code, ['.padding(top = 4.dp', '.testTag("card")', 'clickable(interactionSource = pressSource, indication = null)',
                               '.jsonUIPressScale(press)', '.alpha(', 'Shadow(', '.clip(', '.background(jsonUIPressedColor(',
                               '.indication(pressSource, LocalIndication.current)', '.padding(12'])
    expect(order).to eq(order.sort)
    expect(code).to include('JsonUIPress.resolve(true, null, JsonUIPressKind.View)')
    # tapBackground takes the background's place while pressed, and the drawn one fades
    expect(code).to match(/jsonUIPressedColor\(if \(pressed\) [^\n]*cccccc[^\n]* else [^\n]*eeeeee[^\n]*, press\)/)
    expect(code).not_to include('awaitFirstDown') # the watched press of a still View is not drawn twice
  end

  it 'with kjui.config.json view.pressAnimate true, moves an onClick View that writes neither (V2)' do
    KjuiTools::Compose::Helpers::ModifierBuilder.view_press_default_override = true
    expect(emit({})).to include('JsonUIPress.resolve(true, null, JsonUIPressKind.View)')
    expect(emit('animate' => false)).not_to include('JsonUIPress')
    expect(emit('onClick' => nil)).not_to include('JsonUIPress')
  end

  it 'reads animation, alone or with animate' do
    expect(emit('animation' => 'brand')).to include('JsonUIPress.resolve(null, JsonUIPressAnimation.Named("brand"), JsonUIPressKind.View)')
    expect(emit('animate' => true, 'animation' => { 'type' => 'scale', 'scale' => 0.9, 'opacity' => 0.7, 'duration' => 150 }))
      .to include('JsonUIPressAnimation.Scale(scale = 0.9f, opacity = 0.7f, durationMillis = 150)')
    expect(emit('animation' => 'none')).not_to include('JsonUIPress') # no motion: the standard order (places spec)
  end

  it 'keeps a bound gate on the click, so a shut tap never presses the source' do
    code = emit('animate' => true, 'canTap' => '@{ok}')
    expect(code).to match(/Modifier\.then\(if \([^\n]*ok[^\n]*\) Modifier\.clickable\(interactionSource = pressSource/)
    expect(emit('animate' => true, 'enabled' => '@{on}')).to match(/clickable\(interactionSource = pressSource, indication = null, enabled = [^\n]*on/)
  end

  it 'moves a View with relatively placed children the same way (the ConstraintLayout path)' do
    code = emit('animate' => true, 'background' => '#eeeeee', 'child' => relative_children)
    expect(code).to start_with('ConstraintLayout(')
    order = stage_order(code, ['clickable(interactionSource = pressSource', '.jsonUIPressScale(press)',
                               '.background(jsonUIPressedColor(', '.indication(pressSource'])
    expect(order).to eq(order.sort)
    %w[canTap userInteractionEnabled enabled].each do |gate|
      expect(emit('animate' => true, gate => false, 'child' => relative_children)).not_to include('JsonUIPress'), gate
    end
    still = emit('background' => '#eeeeee', 'child' => relative_children)
    expect(still).not_to include('JsonUIPress')
  end

  it 'the stages compile' do
    chains = [
      emit('animate' => true, 'background' => '#eeeeee', 'tapBackground' => '#cccccc', 'cornerRadius' => 8, 'opacity' => 0.9,
           'shadow' => '#000000|0|2|0.3|4'),
      emit('animation' => { 'type' => 'scale', 'scale' => 0.9 }, 'canTap' => '@{ok}', 'enabled' => '@{on}'),
      emit('animation' => 'brand', 'child' => relative_children, 'tapBackground' => '#cccccc')
    ].map { |code| code[/\.then\(run \{.*\}\)/] || raise("no pressed stages in #{code}") }
    functions = chains.map.with_index { |c, i| "fun chain#{i}(data: Data): Modifier = Modifier#{c}" }.join("\n")
    expect(<<~KOTLIN).to compile_as_kotlin
      #{ComposeStubUniverse.common_stages(functions)}
      class Data(val ok: Boolean? = null, val on: Boolean? = null, val go: (() -> Unit)? = null)
      #{functions}
    KOTLIN
  end
end
