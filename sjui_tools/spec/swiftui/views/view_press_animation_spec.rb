# frozen_string_literal: true

require 'swiftui/converter_factory'
require 'core/tap_accessibility'
require 'core/image_accessibility'
require_relative '../../support/emitted_swift'

# The press animation on an onClick View (animate / animation; SwiftJsonUI
# ViewPress.swift, the design 2026-12-24 §3.4 iOS, candidate D): a View with a
# tap that writes animate (not false) or animation is a
# Button whose style shrinks it and fades its background
# (`.pressAnimatedTap`, `.pressBackground`, `PressFill`). The tap rule's
# accessibility lines stay as they are; its none shape keeps the children
# elements of their own (`accessibility: .unchanged`). Everything else —
# writing neither, animate false, no tap, a tap shut by a literal, any other
# type — is generated as before.
RSpec.describe 'View press animation (sjui)' do
  include EmittedSwift

  before(:all) { SjuiTools::SwiftUI::Views::BaseViewConverter.validation_enabled = false }
  after(:all) { SjuiTools::SwiftUI::Views::BaseViewConverter.validation_enabled = true }
  before { SjuiTools::SwiftUI::Views::BaseViewConverter.view_press_default_override = false }
  after { SjuiTools::SwiftUI::Views::BaseViewConverter.view_press_default_override = nil }

  let(:label) { { 'type' => 'Label', 'text' => 'A' } }

  def emit(json)
    json = Marshal.load(Marshal.dump(json))
    JsonUIShared::ImageAccessibility.annotate!(json, source_path: 'probe.json')
    JsonUIShared::TapAccessibility.annotate!(json)
    factory = SjuiTools::SwiftUI::ConverterFactory.new
    factory.create_converter(json, 0, nil, factory).convert.to_s
  end

  def view(extra)
    { 'type' => 'View', 'onClick' => '@{go}', 'child' => [label] }.merge(extra)
  end

  it 'generates every View that does not move as before' do
    plain = emit(view('background' => '#eeeeee', 'tapBackground' => '#cccccc'))
    expect(plain).to include('.onTapGesture {', '.tracksPress()', '.pressedBackground(')
    [view({}), view('animate' => false, 'animation' => 'scale'), view('animate' => true, 'canTap' => false),
     view('animate' => true, 'userInteractionEnabled' => false), view('animate' => true, 'enabled' => false),
     # animation none is today's View (KotlinJsonUI and kjui alike)
     view('animation' => 'none'), view('animation' => { 'type' => 'none' }), view('animate' => true, 'animation' => 'none'),
     { 'type' => 'View', 'animate' => true, 'child' => [label] },
     # animate is declared on View only (the definitions; kjui and KotlinJsonUI alike)
     { 'type' => 'SafeAreaView', 'onClick' => '@{go}', 'animate' => true, 'child' => [label] },
     { 'type' => 'Label', 'text' => 'A', 'onClick' => '@{go}', 'animate' => true }].each do |json|
      expect(emit(json)).not_to include('pressAnimatedTap', 'pressBackground', 'PressFill', 'View press animation')
    end
    expect(emit(view('animate' => false, 'background' => '#eeeeee'))).to eq(emit(view('background' => '#eeeeee')))
  end

  it 'reads animate and animation, and names the SwiftJsonUI it needs' do
    expect(emit(view('animate' => true))).to include('.pressAnimatedTap(animate: true, accessibility: .combine) {',
                                                     '// Requires SwiftJsonUI >= 10.49.0 (View press animation)')
    expect(emit(view('animation' => 'scale'))).to include('.pressAnimatedTap(animation: .scale(), accessibility:')
    expect(emit(view('animation' => 'brand'))).to include('animation: .named("brand")')
    expect(emit(view('animation' => { 'type' => 'scale', 'scale' => 0.9 })))
      .to include('animation: .scale(scale: 0.9, opacity: 0.8, duration: 100)')
    expect(emit(view('animation' => '@{press}'))).to include('.pressAnimatedTap(accessibility:')
  end

  it 'keeps a bound gate on the motion and on the calls, and calls every onclick name in order' do
    code = emit(view('animate' => true, 'canTap' => '@{ok}'))
    expect(code).to include('.pressAnimatedTap(animate: true, enabled: (data.ok ?? false)')
    expect(code).to match(/if \(data\.ok \?\? false\) \{\s+data\.go\?\(\)\s+\}/)
    code = emit({ 'type' => 'View', 'onclick' => %w[a b], 'animate' => true, 'child' => [label] })
    expect(code).to match(/data\.a\?\(\)\s+data\.b\?\(\)/)
  end

  it 'keeps the tap rule: one combined button, or the children elements of their own around a control' do
    combined = emit(view('animate' => true))
    expect(combined).to include('accessibility: .combine', '.accessibilityElement(children: .combine)', '.accessibilityAddTraits(.isButton)')
  end

  it 'keeps a View that holds a part operated on its own as it is on iOS (the tap rule\'s none shape), and names it once' do
    button = { 'type' => 'Button', 'text' => 'B', 'onClick' => '@{b}' }
    holders = [view('animate' => true, 'child' => [label, button]),
               view('animation' => 'scale', 'child' => [{ 'type' => 'TextField', 'id' => 'name' }]),
               view('animate' => true, 'child' => [{ 'type' => 'ScrollView', 'child' => [label] }]),
               view('animate' => true, 'child' => [{ 'type' => 'View', 'child' => [{ 'type' => 'Label', 'text' => 'x', 'onClick' => '@{x}' }] }]),
               view('animate' => true, 'child' => [{ 'type' => 'MyCard' }])]
    holders.each do |json|
      expect(emit(json)).not_to include('pressAnimatedTap', 'pressBackground', 'PressFill')
      expect(emit(json)).to eq(emit(json.reject { |k, _| %w[animate animation].include?(k) }))
    end
    # the View's own long press keeps the tap shape: it moves (the long press beside the Button, lpD2)
    long = emit(view('animate' => true, 'onLongPress' => '@{lp}'))
    expect(long).to include('.pressAnimatedTap(animate: true, accessibility: .combine, onLongPress: { data.lp?() }) {')
    expect(long).not_to include('.onLongPressGesture')
    expect(emit(view('onLongPress' => '@{lp}'))).to include('.onLongPressGesture {')

    infos = lambda do |json|
      json = Marshal.load(Marshal.dump(json))
      JsonUIShared::TapAccessibility.annotate!(json)
      SjuiTools::SwiftUI::Views::BaseViewConverter.ios_press_infos(json, source_path: 'probe.json')
    end
    got = infos.call({ 'type' => 'View', 'child' => [view('animate' => true, 'child' => [label, button.merge('id' => 'buy')])] })
    expect(got.map { |i| i[:message] })
      .to eq(["'animate' does not move this View on iOS: it holds a part operated on its own (buy). It moves on Android and the web."])
    expect(got.first).to include(level: :info, location: 'probe.json')
    expect(infos.call(view('animation' => 'scale', 'child' => [{ 'type' => 'TextField' }])).first[:message]).to include('(TextField)')
    # not named: written but movable, animate false, animation none, and the view default alone
    [view('animate' => true), view('animate' => false, 'child' => [button]), view('animation' => 'none', 'child' => [button]),
     view('child' => [label, button])].each { |json| expect(infos.call(json)).to be_empty }
  end

  it 'fades the background and the pressed colour, and puts the Button around the drawn box, inside the margins' do
    code = emit(view('animate' => true, 'background' => '#eeeeee', 'tapBackground' => '#cccccc', 'cornerRadius' => 8,
                     'shadow' => '#000000|0|2|0.3|4', 'opacity' => 0.9, 'padding' => 8, 'margins' => [4, 4, 4, 4]))
    expect(code).to include('.pressBackground(base: SwiftJsonUIConfiguration.shared.getColor(for: "#eeeeee") ?? Color.black, ' \
                            'pressed: SwiftJsonUIConfiguration.shared.getColor(for: "#cccccc") ?? Color.black)')
    expect(code).not_to include('.tracksPress', '.pressedBackground(', '.onTapGesture')
    order = ['.padding(8)', '.pressBackground(', '.cornerRadius(8)', '.shadow(', '.opacity(0.9)', '.pressAnimatedTap(', '.padding(.top, 4)']
    expect(order.map { |token| code.index(token) }).to eq(order.map { |token| code.index(token) }.sort)
    expect(emit(view('animate' => true))).not_to include('pressBackground')
    expect(emit(view('animate' => true, 'background' => '#eeeeee'))).to include('.pressBackground(base: SwiftJsonUIConfiguration')
    leaf = emit({ 'type' => 'View', 'onClick' => '@{go}', 'animate' => true, 'width' => 40, 'height' => 40, 'background' => '#ff0000' })
    expect(leaf).to include('PressFill(base: SwiftJsonUIConfiguration.shared.getColor(for: "#ff0000") ?? Color.black)')
  end

  it 'passes a bound tapBackground as a Color?, so a nil one fades the base background' do
    code = emit(view('animate' => true, 'background' => '#eeeeee', 'tapBackground' => '@{tb}'))
    expect(code).to include('pressed: SwiftJsonUIConfiguration.shared.getColor(for: data.tb))')
    expect(code).not_to include('getColor(for: data.tb) ?? Color.clear')
    leaf = emit({ 'type' => 'View', 'onClick' => '@{go}', 'animate' => true, 'width' => 40, 'height' => 40,
                  'background' => '#ff0000', 'tapBackground' => '@{tb}' })
    expect(leaf).to include('pressed: SwiftJsonUIConfiguration.shared.getColor(for: data.tb))')
    # a View that does not move keeps today's pressed colour
    expect(emit(view('background' => '#eeeeee', 'tapBackground' => '@{tb}'))).to include('getColor(for: data.tb) ?? Color.clear')
  end

  it 'moves an onClick View that writes neither where sjui.config.json view.pressAnimate is true' do
    SjuiTools::SwiftUI::Views::BaseViewConverter.view_press_default_override = true
    expect(emit(view({}))).to include('.pressAnimatedTap(accessibility: .combine) {')
    expect(emit(view('animate' => false))).not_to include('pressAnimatedTap')
    expect(emit({ 'type' => 'View', 'child' => [label] })).not_to include('pressAnimatedTap')
  end

  it 'type-checks against the library signatures', :swift_compile do
    stub = <<~SWIFT
      enum ButtonPressAnimation {
          case scale(scale: CGFloat = 0.95, opacity: Double = 0.8, duration: Double = 100)
          case none
          case named(String)
      }
      enum ViewPressAccessibility { case button, combine, unchanged }
      extension View {
          func pressAnimatedTap(animate: Bool? = nil, animation: ButtonPressAnimation? = nil, enabled: Bool = true,
                                accessibility: ViewPressAccessibility = .combine, onLongPress: (() -> Void)? = nil,
                                action: @escaping () -> Void) -> some View { self }
          func pressBackground(base: Color?, pressed: Color? = nil) -> some View { self }
      }
      struct PressFill: View {
          init(base: Color?, pressed: Color? = nil) {}
          var body: some View { EmptyView() }
      }
    SWIFT
    codes = [
      emit(view('animate' => true, 'background' => '#eeeeee', 'tapBackground' => '#cccccc', 'cornerRadius' => 8)),
      emit(view('animation' => { 'type' => 'scale', 'scale' => 0.9 }, 'canTap' => '@{ok}')),
      emit({ 'type' => 'View', 'onClick' => '@{go}', 'animation' => 'brand', 'width' => 40, 'height' => 40, 'background' => '#ff0000' }),
      emit(view('animate' => true, 'background' => '#eeeeee', 'tapBackground' => '@{tb}')),
      emit(view('animate' => true, 'onLongPress' => '@{lp}')),
      emit({ 'type' => 'View', 'onClick' => '@{go}', 'animate' => true, 'width' => 40, 'height' => 40, 'background' => '#ff0000', 'tapBackground' => '@{tb}' })
    ]
    data = ['var lp: (() -> Void)? = nil', 'var go: (() -> Void)? = nil', 'var ok: Bool? = nil', 'var tb: String = ""']
    expect(compilable_view("VStack {\n#{codes.join("\n")}\n}", stubs: stub, data: data)).to compile_as_swift
  end
end
