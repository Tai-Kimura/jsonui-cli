# frozen_string_literal: true

require 'swiftui/views/button_converter'
require 'swiftui/view_registry'
require 'swiftui/converter_factory'
require_relative '../../support/emitted_swift'

# The press animation on a Button (animate / animation; jsonui-cli
# attribute_definitions, SwiftJsonUI ButtonPress.swift): the generated
# StateAwareButtonView passes what the layout wrote — pressAnimate,
# pressAnimation, and pressEnabled while canTap or userInteractionEnabled can
# shut the tap — and a Button that writes neither is generated as before (it
# draws the app's button default, the look it always had).
RSpec.describe SjuiTools::SwiftUI::Views::ButtonConverter do
  include EmittedSwift

  before(:all) { SjuiTools::SwiftUI::Views::BaseViewConverter.validation_enabled = false }
  after(:all) { SjuiTools::SwiftUI::Views::BaseViewConverter.validation_enabled = true }

  def emit(extra)
    factory = SjuiTools::SwiftUI::ConverterFactory.new
    factory.create_converter({ 'type' => 'Button', 'text' => 'Go', 'onClick' => '@{go}' }.merge(extra), 0, nil, factory).convert.to_s
  end

  it 'names the SwiftJsonUI it needs where it passes the press arguments' do
    expect(emit('animate' => true)).to include('// Requires SwiftJsonUI >= 10.49.0 (Button press animation)')
    expect(emit({})).not_to include('Requires SwiftJsonUI >= 10.49.0')
  end

  it 'passes nothing for a Button that writes neither, whatever its gates' do
    expect(emit({})).not_to include('press')
    expect(emit('canTap' => false)).not_to include('press')
    expect(emit('userInteractionEnabled' => '@{ui}')).not_to include('press')
  end

  it 'reads animate and animation' do
    expect(emit('animate' => true)).to include('pressAnimate: true')
    expect(emit('animate' => false)).to include('pressAnimate: false')
    expect(emit('animation' => 'scale')).to include('pressAnimation: .scale()')
    expect(emit('animation' => 'none')).to include('pressAnimation: .none')
    expect(emit('animation' => 'brand')).to include('pressAnimation: .named("brand")')
    expect(emit('animation' => { 'type' => 'none' })).to include('pressAnimation: .none')
    expect(emit('animation' => { 'type' => 'scale', 'scale' => 0.9, 'opacity' => 0.7, 'duration' => 150 }))
      .to include('pressAnimation: .scale(scale: 0.9, opacity: 0.7, duration: 150)')
    expect(emit('animation' => { 'type' => 'scale', 'scale' => 0.9 }))
      .to include('pressAnimation: .scale(scale: 0.9, opacity: 0.8, duration: 100)')
    both = emit('animate' => true, 'animation' => 'scale')
    expect(both.index('pressAnimate:')).to be < both.index('pressAnimation:')
  end

  it 'leaves the kind default to a binding or an object without its type (the validator names both)' do
    expect(emit('animation' => '@{press}')).not_to include('pressAnimation:')
    expect(emit('animation' => { 'scale' => 0.9 })).not_to include('pressAnimation:')
  end

  it 'does not move a Button that cannot be tapped, where either is written' do
    expect(emit('animate' => true, 'canTap' => false)).to include('pressEnabled: false')
    expect(emit('animate' => true, 'userInteractionEnabled' => false)).to include('pressEnabled: false')
    expect(emit('animation' => 'scale', 'canTap' => '@{ok}')).to match(/pressEnabled: [^,\n]*ok/)
    expect(emit('animate' => true, 'userInteractionEnabled' => '@{ui}')).to match(/pressEnabled: [^,\n]*ui/)
    expect(emit('animate' => true)).not_to include('pressEnabled')
  end

  it 'type-checks the arguments against the library signature', :swift_compile do
    stub = <<~SWIFT
      enum ButtonPressAnimation {
          case scale(scale: CGFloat = 0.95, opacity: Double = 0.8, duration: Double = 100)
          case none
          case named(String)
          case legacy
      }
      struct StateAwareButtonView: View {
          init(text: String, action: @escaping () -> Void, isEnabled: Bool = true, width: CGFloat? = nil, height: CGFloat? = nil,
               image: String? = nil, imageTint: Color? = nil, textAlignment: HorizontalAlignment = .center,
               pressAnimate: Bool? = nil, pressAnimation: ButtonPressAnimation? = nil, pressEnabled: Bool = true) {}
          var body: some View { EmptyView() }
      }
      extension View { func jsonuiStoppedControl(_ stopped: Bool) -> some View { self } }
    SWIFT
    # no onClick here: the compile arm's data declares no handler
    codes = [
      emit('animate' => true, 'animation' => { 'type' => 'scale', 'scale' => 0.9, 'opacity' => 0.7, 'duration' => 150 }),
      emit('animation' => 'none', 'canTap' => false),
      emit('animate' => false, 'textAlign' => 'Left', 'image' => 'star'),
      emit('animation' => 'brand', 'userInteractionEnabled' => false)
    ].map { |code| code.sub(/action: \{[^\n]*\},/, 'action: { },') }
    expect(compilable_view("VStack {\n#{codes.join("\n")}\n}", stubs: stub)).to compile_as_swift
  end
end
