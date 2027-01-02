# frozen_string_literal: true

require 'swiftui/views/base_view_converter'
require 'swiftui/converter_factory'
require_relative '../../support/emitted_swift'

# The disabled colours follow `enabled` whether it is written or bound (ticket
# 2026-10-23-bound-enabled-disabled-colors-three-faces). A bound `enabled`
# used to take the base colour always: only a literal `enabled: false` drew
# disabledBackground or disabledFontColor. Now the emit chooses by the
# binding — the base while it is true, the disabled colour while it is false —
# on each surface a View paints (a Rectangle's fill, a PressedFill's base, a
# container's background) and on a Label's font colour.
#
# The drawn arm is DisabledColoursProbeUITests in SwiftJsonUI's
# ConformanceHost (the codegen host builds this emission against the library
# and reads the pixels with `enabled` true and false); this one keeps the
# direction of the choice in jsonui-cli's own gate.
module BoundEnabledColourExprs
  def base_bg = 'SwiftJsonUIConfiguration.shared.getColor(for: "#0000FF") ?? Color.black'
  def bound_bg = 'SwiftJsonUIConfiguration.shared.getColor(for: data.bg) ?? Color.clear'
  def grey = 'SwiftJsonUIConfiguration.shared.getColor(for: "#999999") ?? Color.black'
  def base_fg = 'SwiftJsonUIConfiguration.shared.getColor(for: "#123456") ?? Color.black'
  def dim = 'SwiftJsonUIConfiguration.shared.getColor(for: "#555555") ?? Color.black'
  def on_ = '(data.on ?? false)'
end

RSpec.describe 'sjui disabled colours follow a bound enabled' do
  include EmittedSwift

  before(:all) { SjuiTools::SwiftUI::Views::BaseViewConverter.validation_enabled = false }
  after(:all) { SjuiTools::SwiftUI::Views::BaseViewConverter.validation_enabled = true }

  include BoundEnabledColourExprs

  def emit(node)
    factory = SjuiTools::SwiftUI::ConverterFactory.new
    factory.create_converter(node, 0, nil, factory).convert.to_s
  end

  def view(extra)
    emit({ 'type' => 'View', 'width' => 60, 'height' => 40, 'disabledBackground' => '#999999' }.merge(extra))
  end

  def label(extra)
    emit({ 'type' => 'Label', 'text' => 'x', 'disabledFontColor' => '#555555' }.merge(extra))
  end

  def choice(base, disabled) = "(#{on_} ? #{base} : #{disabled})"

  describe 'a View' do
    it 'a bound enabled: the base while true, disabledBackground while false (fixed and bound base)' do
      expect(view('background' => '#0000FF', 'enabled' => '@{on}')).to include(".fill(#{choice(base_bg, grey)})")
      expect(view('background' => '@{bg}', 'enabled' => '@{on}')).to include(".fill(#{choice(bound_bg, grey)})")
    end

    it 'with children the background chooses the same way' do
      code = view('background' => '#0000FF', 'enabled' => '@{on}', 'child' => [{ 'type' => 'Label', 'text' => 'x' }])
      expect(code).to include(".background(#{choice(base_bg, grey)})")
    end

    it 'with a tapBackground the pressed fill takes the choice as its base' do
      code = view('background' => '#0000FF', 'enabled' => '@{on}', 'tapBackground' => '#00FF00', 'onClick' => '@{go}')
      expect(code).to include("base: #{choice(base_bg, grey)})")
    end

    it 'a literal false: disabledBackground alone, never the base' do
      code = view('background' => '#0000FF', 'enabled' => false)
      expect(code).to include(".fill(#{grey})")
      expect(code).not_to include('#0000FF')
    end

    it 'no enabled: the base alone, no choice' do
      code = view('background' => '#0000FF')
      expect(code).to include(".fill(#{base_bg})")
      expect(code).not_to include('#999999')
    end
  end

  # jsonui-cli ticket ios-android-disabledbackground-four-older-differences: a View's gradient gives way to
  # disabledBackground while disabled, whatever is declared beside it, and stays where none is declared.
  describe 'a View with a gradient' do
    def gradient = 'LinearGradient('

    { 'empty, with a background' => { 'background' => '#0000FF' }, 'empty, without one' => {},
      'with a child' => { 'background' => '#0000FF', 'child' => [{ 'type' => 'Label', 'text' => 'x' }] } }.each do |name, extra|
      it "#{name}: fixed, bound, enabled and undeclared" do
        both = { 'gradient' => %w[#00FF00 #00FF00] }.merge(extra)
        off = view(both.merge('enabled' => false))
        expect(off).to match(/\.(fill|background)\(#{Regexp.escape(grey)}\)/)
        expect(off).not_to include(gradient)

        bound = view(both.merge('enabled' => '@{on}'))
        expect(bound).to match(/\.(fill|background)\(\(#{Regexp.escape(on_)} \? AnyShapeStyle\(LinearGradient\(.*\)\) : AnyShapeStyle\(#{Regexp.escape(grey)}\)\)\)/)
        expect(bound.scan(gradient).size).to eq(1)

        expect(view(both)).to match(/\.(fill|background)\(LinearGradient/)
        [false, '@{on}'].each do |enabled|
          plain = emit({ 'type' => 'View', 'width' => 60, 'height' => 40, 'enabled' => enabled }.merge(both))
          expect(plain).to match(/\.(fill|background)\(LinearGradient/)
          expect(plain).not_to include('AnyShapeStyle')
        end
      end
    end
  end

  describe 'a Label' do
    it 'a bound enabled: fontColor while true, disabledFontColor while false (fixed and bound base)' do
      expect(label('fontColor' => '#123456', 'enabled' => '@{on}')).to include("fontColor: #{choice(base_fg, dim)},")
      expect(label('fontColor' => '@{fg}', 'enabled' => '@{on}')).to include("fontColor: #{choice('data.fg', dim)},")
    end

    it 'a literal false: disabledFontColor alone, never the base' do
      code = label('fontColor' => '#123456', 'enabled' => false)
      expect(code).to include("fontColor: #{dim},")
      expect(code).not_to include('#123456')
    end
  end

  # A Label writes its own background line too, and had left disabledBackground out of it.
  it 'a Label: the background is a choice by the binding, the disabled colour alone for a literal false' do
    expect(label('background' => '#0000FF', 'disabledBackground' => '#999999', 'enabled' => '@{on}')).to include(".background(#{choice(base_bg, grey)})")
    expect(label('disabledBackground' => '#999999', 'enabled' => '@{on}')).to include(".background(#{choice('Color.clear', grey)})")
    expect(label('background' => '#0000FF', 'disabledBackground' => '#999999', 'enabled' => false)).to include(".background(#{grey})")
    expect(label('background' => '#0000FF', 'disabledBackground' => '#999999')).to include(".background(#{base_bg})")
  end

  # jsonui-cli ticket textfield-textview-disabledbackground-narrower-than-common: both text inputs build their own
  # background and had left disabledBackground out.
  describe 'a text input' do
    def input(type, extra)
      emit({ 'type' => type, 'id' => 'f', 'width' => 60, 'height' => 40, 'disabledBackground' => '#999999' }.merge(extra))
    end

    def drawn(type, colour) = type == 'TextField' ? ".background(#{colour})" : "backgroundColor: #{colour},"

    %w[TextField TextView].each do |type|
      it "#{type}: a bound enabled chooses, over a fixed and a bound base" do
        expect(input(type, 'background' => '#0000FF', 'enabled' => '@{on}')).to include(drawn(type, choice(base_bg, grey)))
        expect(input(type, 'background' => '@{bg}', 'enabled' => '@{on}')).to include(drawn(type, choice(bound_bg, grey)))
      end

      it "#{type}: a literal false takes the disabled colour alone" do
        code = input(type, 'background' => '#0000FF', 'enabled' => false)
        expect(code).to include(drawn(type, grey))
        expect(code).not_to include('#0000FF')
      end

      it "#{type}: not disabled, or none declared, the base alone" do
        expect(input(type, 'background' => '#0000FF')).to include(drawn(type, base_bg))
        plain = emit({ 'type' => type, 'id' => 'f', 'background' => '#0000FF', 'enabled' => '@{on}' })
        expect(plain).to include(drawn(type, base_bg))
      end
    end

    it 'no base: the other side is what the input draws without a background' do
      expect(input('TextField', 'enabled' => '@{on}')).to include(drawn('TextField', choice('Color.clear', grey)))
      expect(input('TextView', 'enabled' => '@{on}')).to include(drawn('TextView', choice('Color(UIColor.systemBackground)', grey)))
      expect(input('TextField', {})).not_to include('.background(')
      expect(input('TextView', {})).not_to include('backgroundColor:')
    end

    it 'a read-only TextView is not a disabled one' do
      expect(input('TextView', 'background' => '#0000FF', 'editable' => false)).to include(drawn('TextView', base_bg))
    end
  end

  # A bound disabledBackground with no value is none: what the part draws without one (same ticket).
  it 'a bound disabledBackground with no value falls back to the background, a Button to its own disabled look' do
    dbg = 'SwiftJsonUIConfiguration.shared.getColor(for: data.dbg)'
    bound = { 'disabledBackground' => '@{dbg}', 'background' => '#0000FF' }
    { 'View' => {}, 'Label' => { 'text' => 'x' }, 'TextField' => {}, 'TextView' => {}, 'SelectBox' => { 'items' => ['a'] } }.each do |type, extra|
      part = { 'type' => type, 'id' => 'p', 'width' => 60, 'height' => 40 }.merge(bound, extra)
      expect(emit(part.merge('enabled' => false))).to include("#{dbg} ?? #{base_bg}")
      expect(emit(part.merge('enabled' => '@{on}'))).to include(": #{dbg} ?? #{base_bg})")
      expect(emit(part.merge('enabled' => '@{on}'))).not_to include("#{dbg} ?? Color.clear")
    end
    expect(emit({ 'type' => 'Button', 'text' => 'x', 'enabled' => false }.merge(bound))).to include("disabledBackground: #{dbg},")
    gradient = bound.merge('gradient' => %w[#00FF00 #00FF00])
    expect(view(gradient.merge('enabled' => false))).to include("fill((#{dbg}.map { AnyShapeStyle($0) } ?? AnyShapeStyle(LinearGradient(")
    expect(view(gradient.merge('enabled' => false)).scan(dbg).size).to eq(1)
    expect(view(gradient.merge('enabled' => '@{on}'))).to match(/fill\(\(\(data\.on \?\? false\) \? AnyShapeStyle\(LinearGradient.* : \(#{Regexp.escape(dbg)}\.map/)
  end

  # jsonui-cli ticket ios-android-disabledbackground-four-older-differences: a SelectBox hands its background to SelectBoxView.
  it 'a SelectBox: the list and the date box choose the same way' do
    [{ 'items' => %w[a b] }, { 'selectItemType' => 'Date' }].each do |kind|
      box = ->(extra) { emit({ 'type' => 'SelectBox', 'id' => 's' }.merge(kind, extra)) }
      both = { 'background' => '#0000FF', 'disabledBackground' => '#999999' }
      expect(box.(both.merge('enabled' => '@{on}'))).to include("backgroundColor: #{choice(base_bg, grey)},")
      expect(box.(both.merge('background' => '@{bg}', 'enabled' => '@{on}'))).to include("backgroundColor: #{choice(bound_bg, grey)},")
      expect(box.(both.merge('enabled' => false))).to include("backgroundColor: #{grey},")
      expect(box.(both)).to include("backgroundColor: #{base_bg},")
      none = { 'disabledBackground' => '#999999' }
      expect(box.(none.merge('enabled' => '@{on}'))).to include("backgroundColor: #{choice('Color(UIColor.systemGray6)', grey)},")
      expect(box.(none)).not_to include('backgroundColor:')
      expect(box.('background' => '#0000FF', 'enabled' => '@{on}')).to include("backgroundColor: #{base_bg},")
    end
  end

  # ⚠️ Against stubs: PressedFill / tracksPress are transcribed from SwiftJsonUI
  # PressedBackground.swift (as tap_background_is_the_pressed_background_spec
  # transcribes them), and getColor(for:) takes Any in the library — the
  # overload below stands in for the bound colour's face. The ConformanceHost
  # builds this emission against the library itself.
  it 'compiles as emitted', :swift_compile do
    stubs = <<~SWIFT
      extension View {
          func tracksPress(enabled: Bool = true) -> some View { self }
      }
      struct PressedFill: View {
          init(pressed: Color, base: Color? = nil) {}
          var body: some View { EmptyView() }
      }
      extension SwiftJsonUIConfiguration {
          func getColor(for color: Color?) -> Color? { color }
      }
    SWIFT
    data = ['var on: Bool? = nil', 'var bg: String = ""', 'var fg: Color? = nil', 'var go: (() -> Void)? = nil']
    [
      view('background' => '#0000FF', 'enabled' => '@{on}'),
      view('background' => '@{bg}', 'enabled' => '@{on}'),
      view('background' => '#0000FF', 'enabled' => '@{on}', 'child' => [{ 'type' => 'Label', 'text' => 'x' }]),
      view('background' => '#0000FF', 'enabled' => '@{on}', 'tapBackground' => '#00FF00', 'onClick' => '@{go}'),
      view('background' => '#0000FF', 'enabled' => '@{on}', 'gradient' => %w[#00FF00 #00FF00]),
      view('enabled' => '@{on}', 'gradient' => %w[#00FF00 #00FF00]),
      view('enabled' => '@{on}', 'gradient' => %w[#00FF00 #00FF00], 'background' => '#0000FF', 'disabledBackground' => '@{fg}'),
      view('enabled' => false, 'gradient' => %w[#00FF00 #00FF00], 'disabledBackground' => '@{bg}'),
      view('enabled' => '@{on}', 'background' => '@{bg}', 'disabledBackground' => '@{fg}'),
      label('fontColor' => '#123456', 'enabled' => '@{on}'),
      label('fontColor' => '@{fg}', 'enabled' => '@{on}'),
      label('background' => '#0000FF', 'disabledBackground' => '#999999', 'enabled' => '@{on}')
    ].each do |code|
      expect(compilable_view(code, data: data, stubs: stubs)).to compile_as_swift
    end
  end
end
