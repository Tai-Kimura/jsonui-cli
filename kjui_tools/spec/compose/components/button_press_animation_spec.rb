# frozen_string_literal: true

require 'set'
require_relative '../../../lib/compose/components/button_component'
require_relative '../../support/compose_stub_universe'
require_relative '../../support/kotlin_compiler'

# The press animation on a Button (animate / animation; jsonui-cli
# attribute_definitions, KotlinJsonUI JsonUIPress / JsonUIButton): the generated
# JsonUIButton passes what the layout wrote — pressAnimate, pressAnimation —
# and, for a Button that writes either, its shadow as pressScaledModifier so it
# shrinks with the Button. While canTap or userInteractionEnabled shuts the tap
# it does not move (pressAnimate false: material3's Button is still pressed
# under a closed canTap). A Button that writes neither is generated as before.
RSpec.describe KjuiTools::Compose::Components::ButtonComponent do
  def emit(extra, imports = Set.new)
    described_class.generate({ 'type' => 'Button', 'text' => 'Go', 'onClick' => '@{go}' }.merge(extra), 0, imports)
  end

  let(:shadow) { '#000000|0|2|0.3|4' }

  it 'passes nothing for a Button that writes neither, and keeps its shadow in the modifier' do
    out = emit('shadow' => shadow, 'canTap' => false)
    expect(out).not_to include('press')
    expect(out).to match(/modifier = Modifier[^\n]*\n?[^\n]*dropShadow/)
  end

  it 'reads animate and animation' do
    expect(emit('animate' => true)).to include('pressAnimate = true')
    expect(emit('animate' => false)).to include('pressAnimate = false')
    expect(emit('animation' => 'scale')).to include('pressAnimation = JsonUIPressAnimation.Scale()')
    expect(emit('animation' => 'none')).to include('pressAnimation = JsonUIPressAnimation.None')
    expect(emit('animation' => 'brand')).to include('pressAnimation = JsonUIPressAnimation.Named("brand")')
    expect(emit('animation' => { 'type' => 'scale', 'scale' => 0.9, 'opacity' => 0.7, 'duration' => 150 }))
      .to include('pressAnimation = JsonUIPressAnimation.Scale(scale = 0.9f, opacity = 0.7f, durationMillis = 150)')
    expect(emit('animation' => { 'type' => 'scale' }))
      .to include('JsonUIPressAnimation.Scale(scale = 0.95f, opacity = 0.8f, durationMillis = 100)')
    expect(emit('animation' => '@{press}')).not_to include('pressAnimation')
    expect(emit('animation' => { 'scale' => 0.9 })).not_to include('pressAnimation')
    imports = Set.new
    emit({ 'animation' => 'scale' }, imports)
    expect(imports).to include(:jsonui_press_animation)
  end

  it 'moves the shadow inside the shrink for a Button that writes either' do
    out = emit('animate' => true, 'shadow' => shadow)
    expect(out).to match(/pressScaledModifier = Modifier\.dropShadow\(/)
    expect(out.scan('dropShadow').size).to eq(1)
  end

  it 'does not move a Button whose tap is shut, where either is written' do
    expect(emit('animate' => true, 'canTap' => false)).to include('pressAnimate = false')
    expect(emit('animation' => 'scale', 'userInteractionEnabled' => false)).to include('pressAnimate = false')
    expect(emit('animation' => 'scale', 'canTap' => '@{ok}')).to match(/pressAnimate = if \([^\n]*ok[^\n]*\) null else false/)
    expect(emit('animate' => true, 'userInteractionEnabled' => '@{ui}')).to match(/pressAnimate = if \([^\n]*ui[^\n]*\) true else false/)
  end

  it 'compiles against the library signature' do
    cases = [
      { 'animate' => true, 'shadow' => shadow, 'animation' => { 'type' => 'scale', 'scale' => 0.9 } },
      { 'animation' => 'brand', 'canTap' => '@{ok}' },
      { 'animation' => 'none', 'canTap' => false },
      { 'animate' => false }
    ]
    functions = cases.map.with_index do |extra, i|
      "fun emitted#{i}(data: Data, viewModel: ViewModel) {\n#{emit(extra.merge('onClick' => nil))}\n}"
    end
    emitted = functions.join("\n\n")
    expect(<<~KOTLIN).to compile_as_kotlin
      #{ComposeStubUniverse.common_stages(emitted)}
      class Data(val ok: Boolean? = null)
      class ViewModel
      #{emitted}
    KOTLIN
  end
end
