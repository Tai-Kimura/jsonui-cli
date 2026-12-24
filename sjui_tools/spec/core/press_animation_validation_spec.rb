# frozen_string_literal: true

require 'core/attribute_validator'

# animate / animation (the press animation, attribute_definitions.json Button
# and View). Three shapes the declaration alone lets through are each said
# once by the shared validator (attribute_validator_core check_press_animation):
# an animation object without its type, an animation binding (not read), and
# animate / animation on a View that nothing presses.
RSpec.describe 'sjui validator: the press animation' do
  def warnings(layout, mode = :swiftui)
    SjuiTools::Core::AttributeValidator.new(mode).validate(layout).grep(/animat/)
  end

  it 'takes the written shapes with no word' do
    [
      { 'type' => 'Button', 'text' => 'b', 'onClick' => '@{go}', 'animate' => true },
      { 'type' => 'Button', 'text' => 'b', 'onClick' => '@{go}', 'animation' => 'scale' },
      { 'type' => 'Button', 'text' => 'b', 'onClick' => '@{go}', 'animation' => 'brandBounce' },
      { 'type' => 'Button', 'text' => 'b', 'onClick' => '@{go}',
        'animation' => { 'type' => 'scale', 'scale' => 0.9, 'opacity' => 0.7, 'duration' => 120 } },
      { 'type' => 'View', 'onClick' => '@{go}', 'animate' => false },
      { 'type' => 'View', 'onClick' => '@{go}', 'animation' => 'none' }
    ].each { |layout| expect(warnings(layout)).to eq([]), layout.inspect }
  end

  it 'says an animation object without type, once' do
    w = warnings({ 'type' => 'Button', 'text' => 'b', 'onClick' => '@{go}', 'animation' => { 'scale' => 0.9 } })
    expect(w.grep(/'animation' object on a Button has no 'type'/).size).to eq(1), w.inspect
  end

  it 'says an animation binding is not read, once' do
    w = warnings({ 'type' => 'View', 'onClick' => '@{go}', 'animation' => '@{pressKind}' })
    expect(w.grep(/'animation' on a View is not read from a binding/).size).to eq(1), w.inspect
  end

  it 'says animate on a View without onClick does nothing' do
    w = warnings({ 'type' => 'View', 'animate' => true })
    expect(w.grep(/'animate' on a View without onClick does nothing/).size).to eq(1), w.inspect
    w = warnings({ 'type' => 'View', 'animate' => true, 'animation' => 'scale' })
    expect(w.grep(%r{'animate' / 'animation' on a View without onClick does nothing}).size).to eq(1), w.inspect
  end

  it 'does not ask a Button for onClick' do
    expect(warnings({ 'type' => 'Button', 'text' => 'b', 'animate' => true })).to eq([])
  end

  it 'is SwiftUI / Compose / web only: UIKit warns as for any mode-narrowed attribute' do
    w = SjuiTools::Core::AttributeValidator.new(:uikit).validate({ 'type' => 'Button', 'text' => 'b', 'animate' => true })
    expect(w.grep(/animate/).size).to eq(1), w.inspect
  end
end
