# frozen_string_literal: true

require_relative '../../spec_helper'
require 'react/converters/select_box_converter'
require 'react/converters/view_converter'

RSpec.describe RjuiTools::React::Converters::SelectBoxConverter do
  let(:default_config) { { 'use_tailwind' => true } }

  def create_converter(json_data, config = nil)
    described_class.new(json_data, config || default_config)
  end

  describe '#convert' do
    context 'basic select with string items' do
      it 'generates select with options' do
        converter = create_converter({ 'class' => 'SelectBox', 'items' => ['Option 1', 'Option 2', 'Option 3'] })
        result = converter.convert
        expect(result).to include('<select')
        expect(result).to include('<option value="Option 1">Option 1</option>')
        expect(result).to include('<option value="Option 2">Option 2</option>')
        expect(result).to include('<option value="Option 3">Option 3</option>')
      end
    end

    context 'with hash items' do
      it 'generates options with value and text' do
        converter = create_converter({ 'class' => 'SelectBox', 'items' => [{ 'value' => '1', 'text' => 'First' }, { 'value' => '2', 'text' => 'Second' }] })
        result = converter.convert
        expect(result).to include('<option value="1">First</option>')
        expect(result).to include('<option value="2">Second</option>')
      end
    end

    context 'with items binding' do
      it 'generates dynamic options mapping' do
        converter = create_converter({ 'class' => 'SelectBox', 'items' => '@{options}' })
        result = converter.convert
        expect(result).to include('{data.options?.map((item) => {')
        expect(result).to include('{opt.text || opt.label}')
      end

      # Regression: rjui-selectbox-dynamic-items-assumes-object-shape +
      # rjui-selectbox-dynamic-object-branch-ts2339-on-string-items —
      # canonical items are a plain string array ([String], matching
      # SwiftJsonUI SelectBoxView), so the option row must branch on the
      # element shape, AND the branch must go through a widening cast so
      # string[] declarations don't narrow the object branch to `never`.
      # Object key/value use nullish fallbacks (?? not ||) so an empty-string
      # value ("all items" idiom) stays a valid key/value instead of
      # collapsing to undefined
      # (rjui-selectbox-object-items-empty-value-key-warning).
      # The cast is TypeScript's (a TypeScript project, declared); a config
      # without `typescript` is a JavaScript one, as the file extension says
      # (spec/react/javascript_mode_output_parses_spec.rb). Until jsonui-cli
      # 1.9.0 this converter alone cast whenever the key was not false.
      it 'supports canonical string-array items via a widened typeof branch' do
        converter = create_converter({ 'class' => 'SelectBox', 'items' => '@{sortOptions}' }, { 'use_tailwind' => true, 'typescript' => true })
        result = converter.convert
        expect(result).to include('const opt = item as string | number | { value?: string | number; id?: string | number; text?: string; label?: string };')
        expect(result).to include("typeof opt === 'object' && opt !== null")
        expect(result).to include('<option key={String(opt)} value={String(opt)}>{String(opt)}</option>')
        expect(result).to include("<option key={String(opt.value ?? opt.id ?? '')} value={String(opt.value ?? opt.id ?? '')}>{opt.text || opt.label}</option>")
        expect(result).not_to include('item.value')
        expect(result).not_to include('opt.value || opt.id')
      end

      it 'omits the TS cast in JavaScript mode' do
        converter = create_converter({ 'class' => 'SelectBox', 'items' => '@{sortOptions}' }, { 'use_tailwind' => true, 'typescript' => false })
        result = converter.convert
        expect(result).to include('const opt = item;')
        expect(result).not_to include(' as string')
      end
    end

    context 'with placeholder/hint/prompt' do
      it 'adds a selectable placeholder option (no disabled/hidden so picking clears value)' do
        converter = create_converter({ 'class' => 'SelectBox', 'items' => ['A', 'B'], 'placeholder' => 'Select one...' })
        result = converter.convert
        expect(result).to include('<option value="">Select one...</option>')
        expect(result).not_to include('disabled hidden')
      end

      # Spec canonical `prompt` is the primary key, with hint/placeholder as
      # aliases. Match the iOS / Android SelectBox surfaces.
      it 'accepts prompt as the canonical primary key' do
        converter = create_converter({ 'class' => 'SelectBox', 'items' => ['A', 'B'], 'prompt' => 'Pick a thing' })
        result = converter.convert
        expect(result).to include('<option value="">Pick a thing</option>')
      end

      it 'prefers prompt over hint and placeholder when multiple are present' do
        converter = create_converter(
          'class' => 'SelectBox',
          'items' => ['A', 'B'],
          'prompt' => 'from prompt',
          'hint' => 'from hint',
          'placeholder' => 'from placeholder'
        )
        result = converter.convert
        expect(result).to include('<option value="">from prompt</option>')
        expect(result).not_to include('from hint')
        expect(result).not_to include('from placeholder')
      end
    end

    # An <option>'s own colour only reaches the dropdown popup; the CLOSED
    # control paints the prompt in its own inherited colour. So a declared
    # hintColor was invisible in the only state a non-interacting user sees —
    # measured as an inert conformance fixture (51-A). The `:has` variant is
    # the runtime condition in CSS, so the literal face needs no state.
    context 'with hintColor on the closed control' do
      it 'colours the closed control while the placeholder row is selected' do
        converter = create_converter(
          'class' => 'SelectBox', 'items' => ['A', 'B'],
          'prompt' => 'Choose', 'hintColor' => '#FF0000'
        )
        result = converter.convert
        expect(result).to include("[&:has(option:first-child:checked)]:text-[var(--jui-hint-color)]")
        expect(result).to include("'--jui-hint-color'")
      end

      # placeholderColor was read here as a fallback spelling of hintColor; it
      # is retired (retired_attribute_spellings.json: the build names hintColor)
      it 'no longer reads the retired placeholderColor spelling' do
        converter = create_converter(
          'class' => 'SelectBox', 'items' => ['A', 'B'],
          'prompt' => 'Choose', 'placeholderColor' => '#FF0000'
        )
        expect(converter.convert).not_to include('#FF0000')
      end

      it 'keeps the bound colour on the same custom property' do
        converter = create_converter(
          'class' => 'SelectBox', 'items' => ['A', 'B'],
          'prompt' => 'Choose', 'hintColor' => '@{hintColor}'
        )
        result = converter.convert
        expect(result).to include('[&:has(option:first-child:checked)]:text-[var(--jui-hint-color)]')
        expect(result).to include('ColorManager.cssColor(data.hintColor)')
      end

      # No placeholder row, nothing for the variant to match — and a list box
      # has no closed state at all.
      it 'emits nothing without a placeholder row' do
        converter = create_converter('class' => 'SelectBox', 'items' => ['A', 'B'], 'hintColor' => '#FF0000')
        expect(converter.convert).not_to include('option:first-child:checked')
      end

      it 'emits nothing for a multiple select' do
        converter = create_converter(
          'class' => 'SelectBox', 'items' => ['A', 'B'],
          'prompt' => 'Choose', 'hintColor' => '#FF0000', 'multiple' => true
        )
        expect(converter.convert).not_to include('option:first-child:checked')
      end
    end

    context 'with selectedValue binding' do
      it 'generates value binding' do
        converter = create_converter({ 'class' => 'SelectBox', 'items' => ['A', 'B'], 'selectedValue' => '@{selected}' })
        result = converter.convert
        expect(result).to include('value={data.selected}')
      end
    end

    # selectedItem is the same two-way selection, and wins over selectedValue as on the
    # other paths. It was not read at all: a bound selectedItem reached the page as
    # nothing (ticket selectbox-selected-item-binding-is-read-once, measured in Chromium).
    context 'with selectedItem' do
      it 'binds a bound selectedItem both ways' do
        result = create_converter({ 'class' => 'SelectBox', 'items' => %w[pp qq], 'selectedItem' => '@{choice}' }).convert
        expect(result).to include('value={data.choice}')
        expect(result).to include('data.onChoiceChange?.(')
      end

      it 'starts at a static selectedItem' do
        result = create_converter({ 'class' => 'SelectBox', 'items' => %w[pp qq], 'selectedItem' => 'qq' }).convert
        expect(result).to include('defaultValue="qq"')
      end

      it 'prefers selectedItem to selectedValue' do
        result = create_converter({ 'class' => 'SelectBox', 'items' => %w[pp qq], 'selectedItem' => '@{a}', 'selectedValue' => '@{b}' }).convert
        expect(result).to include('value={data.a}')
        expect(result).not_to include('data.b')
      end
    end

    # Regression: rjui-selectbox-selectedindex-binding-not-emitted —
    # selectedIndex is a two-way binding, so the <select> must be controlled:
    # the bound index resolves to the same value string the <option> rows emit.
    context 'with selectedIndex binding' do
      it 'emits a controlled value resolving dynamic items at the bound index' do
        converter = create_converter({ 'class' => 'SelectBox', 'items' => '@{groupFilterOptions}', 'selectedIndex' => '@{groupFilterIndex}' },
                                     { 'use_tailwind' => true, 'typescript' => true })
        result = converter.convert
        expect(result).to include('value={(() => { const sel = data.groupFilterOptions?.[data.groupFilterIndex ?? -1]')
        expect(result).to include("typeof sel === 'object' ? String(sel.value ?? sel.id ?? '') : String(sel ?? '')")
        expect(result).to include(' as string | number | { value?: string | number; id?: string | number } | undefined')
      end

      it 'omits the TS cast in JavaScript mode' do
        converter = create_converter(
          { 'class' => 'SelectBox', 'items' => '@{opts}', 'selectedIndex' => '@{idx}' },
          { 'use_tailwind' => true, 'typescript' => false }
        )
        result = converter.convert
        expect(result).to include('const sel = data.opts?.[data.idx ?? -1];')
        expect(result).not_to include(' as string')
      end

      it 'indexes into a static value list for static items' do
        converter = create_converter({ 'class' => 'SelectBox', 'items' => ['A', 'B'], 'selectedIndex' => '@{selectedIdx}' })
        result = converter.convert
        expect(result).to include("value={['A', 'B'][data.selectedIdx ?? -1] ?? ''}")
      end

      it 'uses option values for static hash items' do
        converter = create_converter({ 'class' => 'SelectBox', 'items' => [{ 'value' => '1', 'text' => 'First' }, { 'value' => '2', 'text' => 'Second' }], 'selectedIndex' => '@{idx}' })
        result = converter.convert
        expect(result).to include("value={['1', '2'][data.idx ?? -1] ?? ''}")
      end

      it 'prefers selectedValue when both bindings are present' do
        converter = create_converter({ 'class' => 'SelectBox', 'items' => ['A'], 'selectedValue' => '@{val}', 'selectedIndex' => '@{idx}' })
        result = converter.convert
        expect(result).to include('value={data.val}')
        expect(result).not_to include('data.idx ?? -1')
      end

      # The write-back is a NUMBER both ways: the value side resolves the item
      # at the index, so reporting `e.target.value` (a string) contradicted
      # the declared `(value: number) => void` handler.
      it 'reports the selected INDEX back, not the option string' do
        converter = create_converter({ 'class' => 'SelectBox', 'items' => %w[A B], 'selectedIndex' => '@{idx}' })
        expect(converter.convert).to include('onChange={(e) => data.onIdxChange?.(e.target.selectedIndex)}')
      end

      # The placeholder row occupies DOM index 0, and picking it reports -1 —
      # the same "nothing selected" the value side renders for.
      it 'offsets the reported index past a placeholder row' do
        converter = create_converter({ 'class' => 'SelectBox', 'items' => %w[A B],
                                       'prompt' => 'Choose', 'selectedIndex' => '@{idx}' })
        expect(converter.convert).to include('onChange={(e) => data.onIdxChange?.(e.target.selectedIndex - 1)}')
      end
    end

    context 'with static default value' do
      it 'generates defaultValue' do
        converter = create_converter({ 'class' => 'SelectBox', 'items' => ['A', 'B'], 'selectedValue' => 'B' })
        result = converter.convert
        expect(result).to include('defaultValue="B"')
      end
    end

    context 'with onValueChange handler' do
      it 'generates onChange with optional chaining' do
        converter = create_converter({ 'class' => 'SelectBox', 'items' => ['A', 'B'], 'onValueChange' => '@{handleChange}' })
        result = converter.convert
        expect(result).to include('onChange={(e) => data.handleChange?.(e.target.value)}')
      end
    end

    context 'with borderColor' do
      it 'applies border color' do
        converter = create_converter({ 'class' => 'SelectBox', 'items' => ['A'], 'borderColor' => '#CCCCCC' })
        result = converter.convert
        expect(result).to include('border-[#CCCCCC]')
      end
    end

    context 'with fontColor' do
      it 'applies font color' do
        converter = create_converter({ 'class' => 'SelectBox', 'items' => ['A'], 'fontColor' => '#333333' })
        result = converter.convert
        expect(result).to include('text-[#333333]')
      end
    end

    context 'with enabled=false' do
      it 'adds disabled state' do
        converter = create_converter({ 'class' => 'SelectBox', 'items' => ['A'], 'enabled' => false })
        result = converter.convert
        expect(result).to include('disabled')
        expect(result).to include('opacity-50')
        expect(result).to include('cursor-not-allowed')
      end
    end

    context 'with enabled binding (regression: rjui-button-enabled-binding-compares-bool-to-string)' do
      it 'negates the boolean binding instead of comparing to "true"' do
        converter = create_converter({ 'class' => 'SelectBox', 'items' => ['A'], 'enabled' => '@{isEditable}' })
        result = converter.convert
        expect(result).to include('disabled={!data.isEditable}')
        expect(result).not_to include('!== "true"')
      end
    end

    context 'with testId' do
      it 'generates data-testid attribute' do
        converter = create_converter({ 'class' => 'SelectBox', 'items' => ['A'], 'testId' => 'country-select' })
        result = converter.convert
        expect(result).to include('data-testid="country-select"')
      end
    end

    context 'with visibility binding' do
      it 'wraps with conditional rendering' do
        converter = create_converter({ 'class' => 'SelectBox', 'items' => ['A'], 'visibility' => '@{showSelect}' })
        result = converter.convert
        expect(result).to include('{data.showSelect !== "gone" &&')
      end
    end

    # `multiple` is declared platform: react — a list box is a web-only control
    # shape, and the value it reports is an array, not a string.
    context 'multiple' do
      def listbox(extra = {})
        create_converter(
          { 'class' => 'SelectBox', 'id' => 'tags', 'items' => %w[a b],
            'multiple' => true }.merge(extra)
        ).convert
      end

      it 'marks the select as a list box' do
        expect(listbox).to include(' multiple')
      end

      it 'passes size through as the visible row count' do
        expect(listbox('size' => 4)).to include(' size={4}')
        expect(listbox).not_to include('size={')
      end

      # e.target.value on a multi-select is only the FIRST selected option,
      # which silently loses every other selection.
      it 'reports every selected option' do
        expect(listbox('selectedValue' => '@{tags}'))
          .to include('Array.from(e.target.selectedOptions).map((o) => o.value)')
      end

      # React warns at runtime when a multi-select is given a scalar value.
      it 'normalises the bound value to an array' do
        expect(listbox('selectedValue' => '@{tags}'))
          .to include("value={Array.isArray(data.tags) ? data.tags : (data.tags == null || data.tags === '' ? [] : [data.tags])}")
      end

      it 'wraps a literal default value too' do
        expect(listbox('selectedValue' => 'a')).to include('defaultValue={["a"]}')
      end

      # A list box has no closed state to label, so a blank row is just a
      # selectable item meaning "nothing".
      it 'drops the placeholder row' do
        expect(listbox('prompt' => 'Pick')).not_to include('<option value="">')
      end

      it 'drops the arrow gutter and the pointer cursor' do
        result = listbox
        expect(result).not_to include('pr-8')
        expect(result).not_to include('cursor-pointer')
        expect(result).to include('px-3')
        expect(result).not_to include('py-2')
      end

      it 'leaves a single select alone' do
        result = create_converter({ 'class' => 'SelectBox', 'items' => %w[a b],
                                    'selectedValue' => '@{tag}', 'prompt' => 'Pick' }).convert
        expect(result).not_to include(' multiple')
        expect(result).to include('e.target.value')
        expect(result).to include('<option value="">Pick</option>')
      end
    end

    # labelAttributes is the same style object Label takes, and on a <select>
    # the closed-state text IS the label.
    context 'labelAttributes' do
      def styled(label, extra = {})
        create_converter(
          { 'class' => 'SelectBox', 'items' => %w[a], 'labelAttributes' => label }.merge(extra)
        ).convert
      end

      it 'styles the select text' do
        result = styled('fontColor' => '#FF0000', 'fontSize' => 18,
                        'textAlign' => 'Center', 'font' => 'bold')
        expect(result).to include('text-[#FF0000]')
        expect(result).to include('text-center')
        expect(result).to include('font-bold')
      end

      # Tailwind spells colour and font size both with `text-`, so two of them
      # have no defined winner — precedence is stylesheet order, not class
      # order. The override has to replace.
      it 'replaces the component-level colour rather than stacking on it' do
        result = styled({ 'fontColor' => '#FF0000' }, 'fontColor' => '#111111')
        expect(result).to include('text-[#FF0000]')
        expect(result).not_to include('text-[#111111]')
      end

      it 'replaces the component-level font size' do
        result = styled({ 'fontSize' => 18 }, 'fontSize' => 12)
        expect(result.scan(/text-(?:xs|sm|base|lg|xl)/).uniq.length).to eq(1)
      end

      it 'leaves the component-level keys in place for the keys it omits' do
        result = styled({ 'fontColor' => '#FF0000' }, 'fontSize' => 12)
        expect(result).to include('text-[#FF0000]')
        expect(result).to include('text-xs')
      end
    end

    # The browser paints the native arrow at an inset CSS cannot move, so
    # when caretAttributes is present the arrow is removed and redrawn as
    # background layers. When it is absent NOTHING may change — the SelectBox
    # baselines that predate the object are the evidence for that arm, and
    # the first example here is its unit-level shadow.
    context 'caretAttributes' do
      def select_with(caret, extra = {})
        create_converter(
          { 'class' => 'SelectBox', 'id' => 'pick', 'items' => %w[One Two Three],
            'caretAttributes' => caret }.merge(extra)
        ).convert
      end

      # tintColor paints the default chevron only; the app's picture keeps its own colours (the requester's ruling
      # 2026-11-14, the three faces alike; ticket kjui-date-selectbox-caret-attributes-not-emitted). The web drew it so
      # already - a picture is a background layer, which nothing tints - so this pins the rule, list box and Date box.
      [{}, { 'selectItemType' => 'Date' }].each do |mode|
        it "tintColor paints the default chevron, never the picture (#{mode.empty? ? 'list' : 'Date'})" do
          chevron = select_with({ 'tintColor' => '#00C800' }, mode)
          expect(chevron).to match(/<svg [^>]*stroke="currentColor"[^>]*style=\{\{ color: '#00C800' \}\}/)
          picture = select_with({ 'src' => 'ic_calendar', 'tintColor' => '#00C800' }, mode)
          expect(picture).to include('url("/images/ic_calendar.svg")')
          expect(picture).not_to include('#00C800')
          expect(picture).not_to match(/mask|filter:/)
        end
      end

      # The three faces draw one caret (ruling 2026-11-13, ticket kjui-selectbox-fixed-56dp-ignores-wrap-content-
      # height): a 16 x 16 chevron box 12 from the trailing edge, 8 from the text, nothing above or below the text,
      # 12 on the left. The browser's arrow is gone.
      # The default caret is an inline <svg> stroked with currentColor, over the control's trailing edge in a box
      # that takes the control's place in the layout: it follows the text colour and a theme's dark mode at runtime,
      # as the browser's own arrow did up to 2.5.34 (ticket rjui-selectbox-caret-fixed-black-ignores-theme-dark-mode).
      def svg_of(code)
        code[/<svg aria-hidden="true"[^\n]*<\/svg>/]
      end

      it 'draws the library caret when the object is absent' do
        plain = create_converter({ 'class' => 'SelectBox', 'id' => 'pick', 'items' => %w[One Two Three] }).convert
        expect(plain).to include('appearance-none')
        svg = svg_of(plain)
        expect(svg).to include('stroke="currentColor"')
        expect(svg).to include('right-[12px] w-[16px] h-[16px]')
        expect(svg).not_to include('style=')
        expect(plain).not_to include('backgroundImage')
        expect(plain).not_to include('#000000')
        expect(plain).to include("paddingRight: '36px'")
        expect(plain).to include('pl-3')
        expect(plain).not_to match(/\b(pr-8|py-2)\b/)
      end

      it 'keeps the control, its id and its handlers, in a box that takes its place in the layout' do
        code = create_converter({ 'class' => 'SelectBox', 'id' => 'pick', 'items' => %w[a], 'width' => 200,
                                  'weight' => 1, 'responsive' => { 'regular' => { 'width' => 300 } } }).convert
        box = code[/<div className="relative inline-flex[^"]*"/]
        expect(box).to include('w-[200px]')
        expect(box).to include('lg:w-[300px]')
        expect(box).to include('flex-1')
        select = code[/<select[^>]*>/]
        expect(select).to include('id="pick"')
        expect(select).to include('w-full')
        expect(select).not_to include('w-[200px]')
        expect(code.index('<div')).to be < code.index('<select')
        expect(code.index('</select>')).to be < code.index('<svg')
      end

      it "puts the caret at the layout's right padding, side by side as the three faces read it" do
        at = ->(extra) { svg_of(create_converter({ 'class' => 'SelectBox', 'id' => 'pick', 'items' => %w[a] }.merge(extra)).convert) }
        expect(at.call('padding' => 10)).to include('right-[10px]')
        expect(at.call('paddings' => [0, 16])).to include('right-[16px]')
        expect(at.call('padding' => 10, 'paddingRight' => 4)).to include('right-[4px]')
        expect(at.call('paddingRight' => 4, 'caretAttributes' => { 'rightMargin' => 20 })).to include('right-[20px]')
      end

      it 'moves the arrow in from the edge with rightMargin alone (the reported case)' do
        result = select_with('rightMargin' => 12)
        expect(result).to include('appearance-none')
        expect(result).not_to include('pr-8')
        expect(result).to include('pl-3')
        expect(svg_of(result)).to include('right-[12px] w-[16px] h-[16px]')
        expect(result).to include("paddingRight: '36px'")
        expect(result).not_to include('data:image/svg+xml')
      end

      it 'sizes, tints, boxes and insets the caret from the fixture values' do
        result = select_with('width' => 32, 'height' => 32, 'tintColor' => '#FF0000',
                             'background' => '#00AA00', 'rightMargin' => 24)
        svg = svg_of(result)
        expect(svg).to include('right-[24px] w-[32px] h-[32px]')
        expect(svg).to include("style={{ color: '#FF0000' }}")
        # The box stays a background layer of the control, under the svg.
        expect(result).to include("backgroundSize: '32px 32px'")
        expect(result).to include("backgroundPosition: 'right 24px center'")
        expect(result).to include("backgroundRepeat: 'no-repeat'")
        expect(result).to include('linear-gradient(#00AA00, #00AA00)')
        expect(result).to include("paddingRight: '64px'")
        expect(result).not_to include('linear-gradient(#FF0000')
      end

      it 'treats an empty object as the default caret' do
        result = select_with({})
        expect(result).to include('appearance-none')
        expect(svg_of(result)).to include('right-[12px]')
        expect(result).not_to include('linear-gradient(')
      end

      it 'follows the text: fontColor, fixed or bound, strokes the default caret' do
        fixed = create_converter({ 'class' => 'SelectBox', 'id' => 'p', 'items' => %w[a], 'fontColor' => '#FF0000' }).convert
        expect(svg_of(fixed)).to include("style={{ color: '#FF0000' }}")
        bound = create_converter({ 'class' => 'SelectBox', 'id' => 'p', 'items' => %w[a], 'fontColor' => '@{ink}' }).convert
        expect(svg_of(bound)).to match(/style=\{\{ color: .*data\.ink/)
      end

      it 'resolves a colors.json key through ColorManager at runtime' do
        result = select_with('tintColor' => 'brand', 'background' => 'accent')
        expect(svg_of(result)).to match(/style=\{\{ color: .*ColorManager\.\w+\('brand'\)/)
        expect(result).to include("linear-gradient(${(ColorManager.cssColor('accent') ?? 'transparent')}, ${(ColorManager.cssColor('accent') ?? 'transparent')})")
      end

      it 'uses the named asset instead of the chevron when src is given' do
        result = select_with('src' => 'caret.svg', 'rightMargin' => 4)
        expect(result).to include('url("/images/caret.svg")')
        expect(result).not_to include('data:image/svg+xml')
        expect(result).not_to include('<svg')
        expect(result).to include('appearance-none')
      end

      it 'is ignored on a list box' do
        result = select_with({ 'rightMargin' => 12 }, 'multiple' => true)
        expect(result).not_to include('appearance-none')
        expect(result).not_to include('backgroundImage')
        expect(result).not_to include('<svg')
        expect(result).to include('px-3')
      end

      # The date input draws the same caret in place of the browser's calendar mark (ruling 2026-11-13); a tap
      # anywhere still opens the picker (showPicker).
      it 'draws on a date picker too, with the calendar mark removed' do
        result = select_with({ 'rightMargin' => 20 }, 'selectItemType' => 'Date')
        expect(result).to include('<input')
        expect(result).to include('appearance-none')
        expect(result).to include('[&::-webkit-calendar-picker-indicator]:hidden')
        expect(svg_of(result)).to include('right-[20px]')
        expect(result).to include('showPicker')
      end

      # colorScheme "dark" is the Date input's key for a dark background: the browser's calendar mark turned light
      # under it, and the library's caret that replaced the mark does the same (ticket
      # rjui-selectbox-color-scheme-dark-lost-with-the-library-caret). A tintColor still wins; a select (no Date)
      # never read colorScheme and follows its text.
      it 'tints the default caret light on a Date input with a dark colorScheme' do
        base = { 'class' => 'SelectBox', 'id' => 'when', 'items' => %w[a], 'selectItemType' => 'Date' }
        dark = create_converter(base.merge('colorScheme' => 'dark')).convert
        expect(svg_of(dark)).to include("style={{ color: '#FFFFFF' }}")
        expect(dark).to include("colorScheme: 'dark'")
        expect(svg_of(create_converter(base.merge('colorScheme' => 'light')).convert)).not_to include('style=')
        expect(svg_of(create_converter(base).convert)).not_to include('style=')
        tinted = create_converter(base.merge('colorScheme' => 'dark', 'caretAttributes' => { 'tintColor' => '#00FF00' })).convert
        expect(svg_of(tinted)).to include("style={{ color: '#00FF00' }}")
        select = create_converter(base.merge('selectItemType' => nil, 'colorScheme' => 'dark').compact).convert
        expect(svg_of(select)).not_to include('style=')
      end
    end

    context 'date picker' do
      def picker(extra)
        create_converter(
          { 'class' => 'SelectBox', 'id' => 'when', 'selectItemType' => 'Date' }.merge(extra)
        ).convert
      end

      # `step` is in seconds, so the interval is minutes * 60.
      it 'turns minuteInterval into a step on a time input' do
        expect(picker('datePickerMode' => 'time', 'minuteInterval' => 15)).to include('step={900}')
        expect(picker('datePickerMode' => 'datetime', 'minuteInterval' => 5)).to include('step={300}')
      end

      # A date input has no minutes to step through.
      it 'ignores minuteInterval on a date-only input' do
        expect(picker('minuteInterval' => 15)).not_to include('step=')
      end

      # The wheel/compact chrome is UIKit's; what the web can honour is whether
      # the picker is presented or merely available.
      it 'opens the picker on focus for graphical and inline' do
        expect(picker('datePickerStyle' => 'graphical')).to include('onFocus={(e) => e.currentTarget.showPicker?.()}')
        expect(picker('datePickerStyle' => 'inline')).to include('onFocus={(e) => e.currentTarget.showPicker?.()}')
      end

      it 'does not open on focus for the wheel styles or by default' do
        expect(picker('datePickerStyle' => 'wheel')).not_to include('onFocus')
        expect(picker('datePickerStyle' => 'compact')).not_to include('onFocus')
        expect(picker({})).not_to include('onFocus')
      end

      # A native date input opens its calendar only from the indicator at the
      # right edge; a click anywhere else merely focuses the field. Reported
      # 2026-09-14 on a web admin face: the visible box is what a person taps.
      # Every date input — any mode, any style, or none — opens on click.
      # Until then `picker({})` emitted no showPicker at all (the inverted arm
      # below pins that this is deliberate, not a leak of the focus hook).
      it 'opens the picker on a click anywhere in the field, whatever the style' do
        click = 'onClick={(e) => { try { e.currentTarget.showPicker?.(); } catch {} }}'
        expect(picker({})).to include(click)
        expect(picker('datePickerStyle' => 'wheel')).to include(click)
        expect(picker('datePickerStyle' => 'graphical')).to include(click)
        expect(picker('datePickerMode' => 'time')).to include(click)
        expect(picker('datePickerMode' => 'datetime')).to include(click)
      end

      it 'keeps the click hook out of a select that is not a date picker' do
        result = create_converter(
          { 'class' => 'SelectBox', 'id' => 'kind', 'items' => %w[a b] }
        ).convert
        expect(result).not_to include('showPicker')
      end

      # The click hook is guarded: showPicker throws where it cannot open, and
      # the native control must stay usable there.
      it 'guards showPicker so an engine that refuses it falls back to the native control' do
        expect(picker({})).to include('try { e.currentTarget.showPicker?.(); } catch {}')
      end

      # A string assert is not a compile. The handlers are typed by the real
      # lib.dom `HTMLInputElement` (tsc's default lib for ES2020 carries DOM),
      # so `showPicker` is checked against the declaration the consumer build
      # sees, not a stub. `input` is narrowed from the support ambient's
      # `any` so the arrow parameters are contextually typed — with `any`
      # props `e` would be `any` and a misspelt member would type-check.
      # The value helpers and `data` are declared as the consumer's
      # generated module declares them (string in, string out).
      DATE_INPUT_TS = <<~TS
        declare namespace JSX {
          interface IntrinsicElements {
            input: {
              id?: string; className?: string; type?: string; value?: string;
              min?: string; max?: string; step?: number; disabled?: boolean;
              onChange?: (e: { target: HTMLInputElement }) => void;
              onFocus?: (e: { currentTarget: HTMLInputElement }) => void;
              onClick?: (e: { currentTarget: HTMLInputElement }) => void;
              style?: { [key: string]: string };
            };
          }
        }
        declare const data: { day: string; at: string;
                              onDayChange?: (v: string) => void; onAtChange?: (v: string) => void };
        declare function toIsoDateValue(v: string | null | undefined, kind: string, format?: string | null): string;
        declare function formatDateValue(v: string | null | undefined, kind: string): string;
      TS

      def as_component(code)
        "export const Emitted = (): JSX.Element => (\n#{code}\n);\n"
      end

      it 'the emitted date input type-checks: default, graphical with a binding, datetime with a format' do
        expect(as_component(picker({}))).to compile_as_typescript.with_ambient(DATE_INPUT_TS)
        expect(as_component(picker('selectedDate' => '@{day}', 'datePickerStyle' => 'graphical')))
          .to compile_as_typescript.with_ambient(DATE_INPUT_TS)
        expect(as_component(picker('datePickerMode' => 'datetime', 'selectedDate' => '@{at}',
                                   'dateStringFormat' => 'yyyy/MM/dd HH:mm')))
          .to compile_as_typescript.with_ambient(DATE_INPUT_TS)
      end

      # Control for the arm above: the same emit with the member misspelt
      # must NOT type-check, or the arm is not looking at the handler.
      it 'the compile arm sees the handler (a misspelt showPicker is rejected)' do
        broken = picker({}).sub('showPicker?.()', 'showPickr?.()')
        expect(broken).to include('showPickr')
        expect(as_component(broken)).not_to compile_as_typescript.with_ambient(DATE_INPUT_TS)
      end

      # The value is the mode's fixed pattern, apart from dateStringFormat; the
      # input speaks ISO, so every value goes in through toIsoDateValue (the
      # fixed pattern, then dateStringFormat) and comes out through
      # formatDateValue, which is given no format at all (ticket
      # 2026-12-13-sjui-selectbox-time-value-is-display-text). The helper
      # itself is checked against the shared vectors in
      # spec/react/select_box_date_value_spec.rb.
      it 'reports the fixed value whatever dateStringFormat says, and reads it as the second pattern' do
        result = picker('dateStringFormat' => 'yyyy/MM/dd', 'selectedDate' => '@{day}')
        expect(result).to include("value={toIsoDateValue(data.day, 'date', 'yyyy/MM/dd')}")
        expect(result).to include("data.onDayChange?.(formatDateValue(e.target.value, 'date'))")
        expect(result).not_to include("formatDateValue(e.target.value, 'yyyy/MM/dd'")
      end

      it 'passes the input type to both helpers' do
        result = picker('datePickerMode' => 'time', 'dateStringFormat' => 'h:mm a', 'selectedDate' => '@{at}')
        expect(result).to include("value={toIsoDateValue(data.at, 'time', 'h:mm a')}")
        expect(result).to include("formatDateValue(e.target.value, 'time')")
        dt = picker('datePickerMode' => 'dateAndTime', 'selectedDate' => '@{at}')
        expect(dt).to include('type="datetime-local"')
        expect(dt).to include("value={toIsoDateValue(data.at, 'datetime-local')}")
        expect(dt).to include("formatDateValue(e.target.value, 'datetime-local')")
      end

      # dateAndTime's value has a space where the input's ISO has a T, so even
      # with no format the value is converted rather than passed through.
      it 'converts without a declared format too' do
        result = picker('selectedDate' => '@{day}')
        expect(result).to include("value={toIsoDateValue(data.day, 'date')}")
        expect(result).to include("data.onDayChange?.(formatDateValue(e.target.value, 'date'))")
        expect(result).not_to include('(e.target.value)')
      end

      it 'reads a static value and the bounds as the value is' do
        result = picker('datePickerMode' => 'dateAndTime', 'dateStringFormat' => 'yyyy/MM/dd H:mm',
                        'selectedDate' => '2026-12-13 02:00', 'minimumDate' => '@{from}',
                        'maximumDate' => '2026-12-31 23:59')
        expect(result).to include("defaultValue={toIsoDateValue('2026-12-13 02:00', 'datetime-local', 'yyyy/MM/dd H:mm')}")
        expect(result).to include("min={toIsoDateValue(data.from, 'datetime-local', 'yyyy/MM/dd H:mm')}")
        expect(result).to include("max={toIsoDateValue('2026-12-31 23:59', 'datetime-local', 'yyyy/MM/dd H:mm')}")
      end

      # A Date SelectBox's value is its selectedDate alone (the orchestrator's ruling,
      # jsonui-cli 1.9.0): selectedValue and the undeclared `value` were read
      # after it, and not by sjui.
      # selectItemType as written (the SSoT enum): "date" is a list box here as
      # on every path — it was compared downcased and drew a date input on web
      # only.
      it 'is a date input for "Date" alone' do
        expect(picker({})).to include('type="date"')
        lower = create_converter({ 'class' => 'SelectBox', 'id' => 'when', 'selectItemType' => 'date', 'items' => %w[a b] }).convert
        expect(lower).not_to include('type="date"')
        expect(lower).to include('<select')
      end

      it 'reads its value from selectedDate alone' do
        %w[selectedValue value].each do |other|
          bound = picker(other => '@{other}')
          expect(bound).not_to include('data.other'), other
          expect(bound).not_to include('onOtherChange'), other
          expect(picker(other => '2026-01-01')).not_to include('2026-01-01'), other
        end
        both = picker('selectedDate' => '@{day}', 'selectedValue' => '@{other}')
        expect(both).to include("value={toIsoDateValue(data.day, 'date')}")
        expect(both).not_to include('data.other')
      end
    end
  end
end

# An enum value is its declared spelling, case and all (1.9.0): a spelling
# declared in no case is drawn as no declared value is — the default — on
# every path, as the validator names it. The two values the ruling names:
# View.orientation declares `horizontal`, SelectBox.selectItemType `Date`.
RSpec.describe 'rjui: an enum value is its declared spelling, case and all' do
  let(:config) { { 'use_tailwind' => true } }

  def view_classes(orientation)
    kids = [{ 'type' => 'Label', 'text' => 'a' }, { 'type' => 'Label', 'text' => 'b' }]
    RjuiTools::React::Converters::ViewConverter.new({ 'type' => 'View', 'orientation' => orientation, 'child' => kids }, config)
                                                .send(:build_class_name)
  end

  def date_picker?(item_type)
    RjuiTools::React::Converters::SelectBoxConverter.new({ 'class' => 'SelectBox', 'id' => 's', 'selectItemType' => item_type }, config)
                                                     .send(:date_picker?)
  end

  it "orientation: 'horizontal' is a flex row; 'Horizontal' is not" do
    expect(view_classes('horizontal')).to include('flex-row')
    expect(view_classes('Horizontal')).not_to include('flex-row')
  end

  it "selectItemType: 'Date' is a date picker; 'date' is not" do
    expect(date_picker?('Date')).to be(true)
    expect(date_picker?('date')).to be(false)
  end
end
