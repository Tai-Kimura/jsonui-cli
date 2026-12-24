# frozen_string_literal: true

require 'set'
require_relative '../../../lib/compose/components/container_component'
require_relative '../../support/compose_stub_universe'
require_relative '../../support/kotlin_compiler'

# A View with relatively placed children (align*View / align*OfView) is
# generated as a ConstraintLayout (container_component's
# has_relative_positioning?). That path built its own modifier chain and had
# no alignment, shadow or clickable: the node called no onClick, onLongPress,
# pan or pinch and drew no shadow in generated code, while the dynamic face,
# which builds it with the standard order, did (ticket
# kjui-tools-constraintlayout-view-onclick-not-wired). Its chain is now the
# container's, stage for stage.
RSpec.describe KjuiTools::Compose::Components::ConstraintLayoutComponent do
  let(:relative_children) do
    [{ 'type' => 'Label', 'id' => 'a', 'text' => 'A' }, { 'type' => 'Label', 'id' => 'b', 'text' => 'B', 'alignTopView' => 'a' }]
  end
  let(:plain_children) { [{ 'type' => 'Label', 'id' => 'a', 'text' => 'A' }] }

  def chain(json, children, parent_type = nil)
    code = KjuiTools::Compose::Components::ContainerComponent.generate(
      json.merge('child' => children), 0, Set.new, parent_type
    )[:code]
    code[/modifier = Modifier(.*?)\n\) \{/m, 1] || ''
  end

  def same_chain(json, parent_type = nil)
    relative = chain(json, relative_children, parent_type)
    expect(relative).to eq(chain(json, plain_children, parent_type)), "#{json.inspect}\n#{relative}"
  end

  it 'calls onClick, onLongPress, pan and pinch, as the container does' do
    same_chain('type' => 'View', 'id' => 'card', 'width' => 200, 'height' => 100, 'onClick' => '@{go}')
    same_chain('type' => 'View', 'id' => 'card', 'width' => 200, 'height' => 100, 'onClick' => '@{go}', 'onLongPress' => '@{hold}',
               'onPan' => '@{pan}', 'onPinch' => '@{pinch}')
    code = chain({ 'type' => 'View', 'width' => 200, 'height' => 100, 'onClick' => '@{go}' }, relative_children)
    expect(code).to include('.clickable')
  end

  it 'draws the shadow, the gates and the stages in the container order' do
    same_chain('type' => 'View', 'id' => 'card', 'width' => 200, 'height' => 100, 'margins' => [4, 4, 4, 4], 'padding' => 8,
               'opacity' => 0.9, 'shadow' => '#000000|0|2|0.3|4', 'background' => '#eeeeee', 'cornerRadius' => 8,
               'tapBackground' => '#cccccc', 'onClick' => '@{go}', 'canTap' => '@{ok}', 'enabled' => '@{on}')
    same_chain('type' => 'View', 'width' => 200, 'height' => 100, 'onClick' => '@{go}', 'userInteractionEnabled' => false)
    same_chain('type' => 'View', 'width' => 200, 'height' => 100, 'userInteractionEnabled' => '@{ui}')
  end

  it 'takes its alignment and weight in a parent as the container does' do
    same_chain({ 'type' => 'View', 'width' => 200, 'height' => 100, 'alignCenterHorizontal' => true, 'onClick' => '@{go}' }, 'Box')
    same_chain({ 'type' => 'View', 'width' => 0, 'height' => 100, 'weight' => 1, 'onClick' => '@{go}' }, 'Row')
    # weight is a Row's or a Column's: in a Box there is no .weight to call
    same_chain({ 'type' => 'View', 'width' => 200, 'height' => 100, 'weight' => 1, 'onClick' => '@{go}' }, 'Box')
    expect(chain({ 'type' => 'View', 'width' => 200, 'height' => 100, 'weight' => 1 }, relative_children, 'Box'))
      .not_to include('.weight(')
    # a centred View held to a maximum width
    same_chain({ 'type' => 'View', 'width' => 'matchParent', 'maxWidth' => 300, 'height' => 100,
                 'centerHorizontal' => true }, 'Box')
  end

  it 'compiles' do
    chains = [
      chain({ 'type' => 'View', 'id' => 'card', 'width' => 200, 'height' => 100, 'margins' => [4, 4, 4, 4], 'padding' => 8,
              'opacity' => 0.9, 'shadow' => '#000000|0|2|0.3|4', 'background' => '#eeeeee', 'cornerRadius' => 8,
              'tapBackground' => '#cccccc', 'onClick' => '@{go}', 'canTap' => '@{ok}', 'enabled' => '@{on}' }, relative_children),
      chain({ 'type' => 'View', 'id' => 'card', 'width' => 200, 'height' => 100, 'onClick' => '@{go}', 'animate' => true,
              'background' => '#eeeeee', 'tapBackground' => '#cccccc', 'padding' => 8 }, relative_children)
    ]
    expect(chains).to all(include('.clickable'))
    functions = chains.map.with_index { |c, i| "fun chain#{i}(data: Data): Modifier = Modifier#{c}" }.join("\n")
    expect(<<~KOTLIN).to compile_as_kotlin
      #{ComposeStubUniverse.common_stages(functions)}
      class Data(val ok: Boolean? = null, val on: Boolean? = null, val go: (() -> Unit)? = null)
      #{functions}
    KOTLIN
  end

  it 'moves when pressed in the same order' do
    same_chain('type' => 'View', 'id' => 'card', 'width' => 200, 'height' => 100, 'onClick' => '@{go}', 'animate' => true,
               'background' => '#eeeeee', 'tapBackground' => '#cccccc', 'padding' => 8)
  end
end
