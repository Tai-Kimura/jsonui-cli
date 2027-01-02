# frozen_string_literal: true

require_relative 'base_converter'

module RjuiTools
  module React
    module Converters
      class LabelConverter < BaseConverter
        def convert(indent = 2)
          class_attr = build_class_attr
          style_attr = build_style_attr
          # The autoShrink ref rides with the id attribute so every render
          # shape below (plain / hint swap / linkable / partial) carries it —
          # they all place `id_attr` on the element that holds the text.
          id_attr = "#{build_id_attr}#{build_auto_shrink_ref_attr}"
          onclick_attr = build_onclick_attr
          testid_attr = build_testid_attr + build_aria_live_attr
          # A disabledFontColor and a disabledBackground show while `enabled` is false, fixed or
          # bound: the state rides aria-disabled, read by the `aria-disabled:` classes below
          tag_attr = build_tag_attr + (disabled_font_color? || aria_disabled_background? ? build_aria_disabled_attr : '')

          # Check if we need partialAttributes rendering
          #
          # `linkable` chooses between two SHAPES, not two styles, so there is
          # no CSS property a binding could land on. `"@{v}"` is truthy in
          # Ruby, so a bound one always took the linkable branch — frozen ON.
          # A shape decision does have a runtime form in React, though: the
          # ternary. It is the same construct `render_plain_text` already uses
          # for the runtime-emptiness hint swap below, so the interaction with
          # `wrap_with_visibility` (which patches the FIRST opening tag) is
          # the one this file already lives with rather than a new one.
          linkable = attributes['linkable']
          linkable_expr = bound_value_expr(linkable)
          jsx = if partial_attributes_list
            render_partial_attributes(indent, id_attr, class_attr, style_attr, onclick_attr, testid_attr, tag_attr)
          elsif linkable_expr
            <<~JSX.chomp
              #{indent_str(indent)}{(#{linkable_expr}) ? (
              #{render_linkable_text(indent + 2, id_attr, class_attr, style_attr, onclick_attr, testid_attr, tag_attr)}
              #{indent_str(indent)}) : (
              #{render_plain_text(indent + 2, id_attr, class_attr, style_attr, onclick_attr, testid_attr, tag_attr)}
              #{indent_str(indent)})}
            JSX
          elsif linkable
            render_linkable_text(indent, id_attr, class_attr, style_attr, onclick_attr, testid_attr, tag_attr)
          else
            render_plain_text(indent, id_attr, class_attr, style_attr, onclick_attr, testid_attr, tag_attr)
          end

          wrap_with_visibility(jsx, indent)
        end

        protected

        # The ref the hoisted autoShrink effect writes through. A literal id is
        # the contract between the two halves — MUST stay in sync with
        # ReactGenerator#auto_shrink_ref_name / #extract_auto_shrink_targets.
        # Without an id there is nothing to hoist, so the Label simply renders
        # at its declared size.
        def build_auto_shrink_ref_attr
          shrink = attributes['autoShrink']
          return '' if shrink.nil? || shrink == false || shrink == 'false'

          id = extract_id
          return '' unless id.is_a?(String) && !id.empty? && !id.include?('@{')

          " ref={#{snake_to_camel_id(id)}ShrinkRef}"
        end

        # The plain single-span label, with the hint swap when configured.
        #
        # The hint replaces the text when the text is empty, with or without
        # `hintAttributes` (user ruling 2026-10-05; it used to require both,
        # after UIKit SJUILabel — hint_config). `placeholder` is the declared
        # alias of `hint`; `hintAttributes.fontColor` wins over `hintColor`.
        def render_plain_text(indent, id_attr, class_attr, style_attr, onclick_attr, testid_attr, tag_attr)
          raw = attributes['text'] || ''
          hint = hint_config
          common = "#{style_attr}#{onclick_attr}#{testid_attr}#{tag_attr}"
          # The hint span merges the hint styling into the (possibly present)
          # dynamic style attribute — two style props on one element is
          # invalid JSX.
          hint_common = hint ? "#{merged_hint_style(style_attr, hint)}#{onclick_attr}#{testid_attr}#{tag_attr}" : common

          if hint && raw.strip.empty?
            # Statically empty: the hint IS the content.
            return "#{indent_str(indent)}<span#{id_attr}#{class_attr}#{hint_common}>#{line_spacing_wrap(hint_child(hint[:text]))}</span>"
          end

          if hint && pure_binding_text?(raw)
            # Runtime emptiness: two spans, one rendered. An empty string is
            # falsy in JS, which is exactly the SJUILabel `string.isEmpty`
            # test.
            expr = extract_binding_property(raw)
            text_node = convert_text_binding(raw)
            return <<~JSX.chomp
              #{indent_str(indent)}{(#{expr}) ? (
              #{indent_str(indent + 2)}<span#{id_attr}#{class_attr}#{common}>#{line_spacing_wrap(text_node)}</span>
              #{indent_str(indent)}) : (
              #{indent_str(indent + 2)}<span#{id_attr}#{class_attr}#{hint_common}>#{line_spacing_wrap(hint_child(hint[:text]))}</span>
              #{indent_str(indent)})}
            JSX
          end

          text = convert_text_binding(raw)
          "#{indent_str(indent)}<span#{id_attr}#{class_attr}#{common}>#{line_spacing_wrap(text)}</span>"
        end

        # The hint as a JSX child: the text, or a bound hint's expression.
        def hint_child(text)
          expr = bound_value_expr(text)
          expr ? "{#{expr}}" : escape_jsx_text(text)
        end

        def merged_hint_style(style_attr, hint)
          return style_attr if hint[:parts].empty?

          if style_attr.include?('style={{')
            # The block form: a replacement STRING reads `\'` / `\\` as sub's
            # own escapes (`\'` is the text after the match), and a hint
            # font's escaped quote vanished — unseen while a Label with a hint
            # had no inline style of its own; every Label has one now (its
            # Configuration.Font.resolve spread).
            style_attr.sub(/ \}\}$/) { ", #{hint[:parts].join(', ')} }}" }
          else
            " style={{ #{hint[:parts].join(', ')} }}"
          end
        end

        # {text:, style:} when the hint contract is satisfied. Styling is
        # emitted as INLINE STYLE on purpose: appending a second `text-*`
        # class would race the base font classes on stylesheet order (the
        # known Tailwind trap), while an inline style always wins. Theme
        # colour names resolve through the generated `--color-*` variables
        # (theme.css); hex values pass through.
        def hint_config
          # `hint` shows whether or not `hintAttributes` is declared (user
          # ruling 2026-10-05, attribute_semantics labelHint); without them it
          # is drawn in the default subdued hint colour at the Label's own
          # font — gray-400, the hint default the rest of rjui uses (SelectBox).
          attrs = attributes['hintAttributes'].is_a?(Hash) ? attributes['hintAttributes'] : {}
          hint = attributes['hint'] || attributes['placeholder']
          return nil unless hint.is_a?(String) && !hint.empty?

          color = attrs['fontColor'] || attributes['hintColor'] || '#9CA3AF'
          parts = []
          if has_binding?(color)
            # Was dropped outright. A runtime colour resolves the same way
            # every other bound colour in this tree does, so a palette name
            # still becomes a real value instead of reaching CSS as a token.
            parts << "color: #{color_style_expr(color)}"
          elsif color
            css = color.to_s.start_with?('#') ? TailwindMapper.css_hex(color) : "var(--color-#{color})"
            parts << "color: '#{css}'"
          end
          parts << "fontSize: '#{TailwindMapper.font_size_css(attrs['fontSize'], **font_scale_opts)}'" if attrs['fontSize']
          # `font` is a weight name or a family, as on the Label itself
          # (TailwindMapper.map_font): `bold` went to fontFamily and the hint
          # fell back to the browser's serif at the regular weight.
          if attrs['font']
            weight = HINT_FONT_WEIGHTS[attrs['font'].to_s.downcase]
            parts << (weight ? "fontWeight: #{weight}" : "fontFamily: #{JsonUIShared::StringLiterals.ts_single(attrs['font'])}")
          end
          # The hint's own lineHeightMultiple: m x the line of its font size
          # (ruling B, own_line) — it was not read at all.
          if (multiple = attrs['lineHeightMultiple'])
            line = multiplied_line(attrs['fontSize'] || attributes['fontSize'], multiple)
            parts << "lineHeight: #{line}"
          end
          { text: hint, parts: parts }
        end

        def pure_binding_text?(raw)
          raw.is_a?(String) && raw.strip.match?(/\A@\{[^}]+\}\z/)
        end

        # The partialAttributes entries, or nil when the label has none. One
        # definition so the render branch and the class builder can't disagree
        # about whether this label is multi-run.
        def partial_attributes_list
          partials = attributes['partialAttributes']
          return nil unless partials.is_a?(Array) && !partials.empty?

          partials
        end

        # True when the label renders as several sibling nodes rather than one
        # text node: partialText returns a node per run, and linkable splits
        # the text around each detected URL.
        def multi_run_text?
          !partial_attributes_list.nil? || !!attributes['linkable']
        end

        # A static multi-line cap, which `line-clamp-N` renders through
        # `display: -webkit-box`. `lines: 1` is `truncate` instead — that one
        # sets no display and still wants a block box. A BOUND cap goes to the
        # inline style, which carries its own display.
        def line_clamped?
          lines = attributes['lines']
          return true if has_binding?(lines)

          lines.is_a?(Numeric) && lines > 1
        end

        # The className attribute, which is an EXPRESSION when the label has a
        # highlight state driven by a binding.
        #
        # A second `text-*` class cannot simply be appended: Tailwind precedence
        # comes from the order rules appear in the stylesheet, not from the order
        # they appear in the attribute, so `text-black text-red-500` picks a
        # winner arbitrarily. The highlight branch therefore REPLACES the base
        # font classes rather than adding to them.
        def build_class_attr
          base = build_class_name
          # A bound userInteractionEnabled: `pointer-events-none` while it is
          # false, on every shape (plain, hint, linkable, partialAttributes) —
          # the tap rule's gate, as a View takes it (build_responsive_class_attr).
          # Only the literal `false` reached the Label; a binding was dropped,
          # so its taps and its links answered whatever the value was (4f
          # ruling, jsonui-cli 1.9.0).
          gate = interaction_class_expression
          highlight = highlight_classes
          return class_literal(base, gate) if highlight.empty?

          condition = selected_condition
          return class_literal(base, gate) if condition.nil?

          swapped = (base.split(/\s+/) - overridden_font_classes + highlight).join(' ')
          # A literal `selected: true` needs no runtime branch.
          return class_literal(swapped, gate) if condition == 'true'

          return " className={#{condition} ? `#{swapped} #{gate}` : `#{base} #{gate}`}" if gate

          " className={#{condition} ? \"#{swapped}\" : \"#{base}\"}"
        end

        # The className of one class list, with the bound gate appended when
        # there is one (a template literal — the static list stays a string).
        def class_literal(classes, gate)
          gate ? " className={`#{classes} #{gate}`}" : " className=\"#{classes}\""
        end

        # Classes for the highlight state, from `highlightAttributes` or, when
        # that yields nothing usable, from `highlightColor`.
        #
        # Canonical semantics come from the iOS UIKit runtime, which keeps two
        # attribute dictionaries and swaps on `selected`
        # (SJUILabel#applyAttributedText); its creator prefers a non-empty
        # `highlightAttributes` and otherwise falls back to `highlightColor`.
        def highlight_classes
          attrs = attributes['highlightAttributes']
          classes = []

          if attrs.is_a?(Hash)
            classes << TailwindMapper.map_font_size(attrs['fontSize'], **font_scale_opts) if attrs['fontSize']
            # `font` is polymorphic: a weight name or a family. map_font already
            # discriminates, the same way the base path uses it.
            if attrs['font']
              font_class = TailwindMapper.map_font(attrs['font'])
              classes << font_class if font_class && !font_class.empty?
            end
            classes << TailwindMapper.map_color(attrs['fontColor'], 'text') if attrs['fontColor']
            classes.concat(align_classes(attrs['textAlign'], %w[highlightAttributes textAlign]))
          end

          classes = classes.reject { |c| c.nil? || c.empty? }
          if classes.empty? && attributes['highlightColor']
            # The highlight set is swapped by a runtime `className={cond ? …}`
            # ternary, so it has to stay a CLASS — an inline style would apply
            # in both states. A bound colour cannot be a palette class
            # (`map_color` built `text-@{v}`), so it rides a custom property
            # the arbitrary value reads back.
            highlight_color = attributes['highlightColor']
            classes = [
              bound_state_color_class(highlight_color, custom_property: '--jui-highlight-color', prefix: 'text') ||
                TailwindMapper.map_color(highlight_color, 'text')
            ]
          end
          classes.reject { |c| c.nil? || c.empty? }
        end

        # The exact base classes the highlight set replaces. Recomputed rather
        # than pattern-matched: Tailwind spells both colour and font size with a
        # `text-` prefix (`text-[#FF0000]`, `text-[24px]`), so a prefix match
        # cannot tell them apart, but the strings the base emitted are knowable.
        def overridden_font_classes
          attrs = attributes['highlightAttributes']
          attrs = {} unless attrs.is_a?(Hash)
          overridden = []

          if attrs['fontColor'] || attributes['highlightColor']
            overridden << TailwindMapper.map_color(attributes['fontColor'], 'text') if attributes['fontColor']
          end
          if attrs['fontSize'] && attributes['fontSize']
            overridden.concat(TailwindMapper.map_font_size(attributes['fontSize'], **font_scale_opts).split(' '))
          end
          if attrs['font']
            overridden << TailwindMapper.map_font(attributes['font']) if attributes['font']
            if attributes['fontWeight']
              overridden << TailwindMapper.map_font_weight(attributes['fontWeight'])
            end
          end
          overridden.concat(align_classes(attributes['textAlign'])) if attrs['textAlign']
          overridden.reject { |c| c.nil? || c.empty? }
        end

        # textAlign costs two classes, not one: the base converter maps it to
        # `text-*`, and a single-run label is a flex container so this converter
        # also maps it to `justify-*`. A highlight that changes the alignment has
        # to replace both, or the flex justification keeps the old value and wins.
        #
        # *attribute*: Label.textAlign, or the highlight's own declaration
        # (%w[highlightAttributes textAlign] — Left / Right / Center only).
        def align_classes(value, attribute = 'textAlign')
          return [] unless value.is_a?(String)

          classes = [TailwindMapper.map_text_align(value, 'Label', attribute)]
          unless multi_run_text?
            case JsonUIShared::EnumSpelling.lowered(value, 'Label', attribute)
            when 'center' then classes << 'justify-center'
            when 'right' then classes << 'justify-end'
            when 'left' then classes << 'justify-start'
            end
          end
          classes.reject { |c| c.nil? || c.empty? }
        end

        # The line of a Label that declares no line height, as a multiple of
        # its font size: the stylesheet's `line-height: 1.5` (Tailwind's
        # preflight), which every Label inherits.
        DEFAULT_LINE_HEIGHT = 1.5

        # A single-run label's horizontal, by textAlign (keyed lowercase):
        # the `justify-*` TailwindMapper.map_label_gravity gives a declared
        # value, as the CSS value a bound one needs at run time.
        LABEL_ACROSS_JUSTIFY = { 'left' => 'flex-start', 'center' => 'center', 'right' => 'flex-end' }.freeze

        # L, the line of a Label of this font size that declares no line
        # height, as a CSS number (a multiple of the font size). A size on
        # Tailwind's scale brings its own line with its `text-*` class
        # (text-2xl: 32 at 24px, its `--text-2xl--line-height`), and the var
        # follows a theme that redefines it; any other size inherits the
        # preflight 1.5. Ruling B multiplies this line: taken as 1.5 for every
        # size, a highlight at 24 drew 1.5 x 36 = 54 where its own line gives
        # 1.5 x 32 = 48. A bound size cannot name its class here and keeps 1.5.
        def own_line(size)
          token = TailwindMapper::FONT_SIZE_MAP[size]
          return DEFAULT_LINE_HEIGHT.to_s unless token

          # Tailwind emits a theme variable only where a utility uses it; the
          # fallback is the default theme's own value, so a hint or highlight
          # whose size class is not on the page still gets its line.
          "var(--#{token}--line-height, #{TAILWIND_LINE_HEIGHTS.fetch(token)})"
        end

        # Tailwind v4's default --text-*--line-height values (line / size).
        TAILWIND_LINE_HEIGHTS = {
          'text-xs' => 1.3333, 'text-sm' => 1.4286, 'text-base' => 1.5, 'text-lg' => 1.5556,
          'text-xl' => 1.4, 'text-2xl' => 1.3333, 'text-3xl' => 1.2, 'text-4xl' => 1.1111,
          'text-5xl' => 1, 'text-6xl' => 1
        }.freeze

        # CSS weights for a hint's `font` weight name (inline style, not a class).
        HINT_FONT_WEIGHTS = {
          'thin' => 100, 'extralight' => 200, 'light' => 300, 'normal' => 400, 'medium' => 500,
          'semibold' => 600, 'bold' => 700, 'extrabold' => 800, 'heavy' => 800, 'black' => 900
        }.freeze

        # own_line as a style value (a bare number or a quoted calc()).
        def own_line_value(size)
          line = own_line(size)
          line == DEFAULT_LINE_HEIGHT.to_s ? line : "'calc(#{line})'"
        end

        # m x own_line, as a style value: a bare number when the line is the
        # preflight 1.5, else a calc() over the token's line.
        def multiplied_line(size, multiple)
          line = own_line(size)
          return (DEFAULT_LINE_HEIGHT * multiple.to_f).round(4).to_s if line == DEFAULT_LINE_HEIGHT.to_s

          "'calc(#{line} * #{multiple.to_f.round(4)})'"
        end

        # The text of a Label that declares lineSpacing, in a block whose
        # negative block margins take back the half spacing above the first
        # line and below the last: the line box adds s / 2 on each side of
        # every line, and only the spacings BETWEEN lines are declared. The
        # Label is a flex container, so the margins reach its height.
        def line_spacing_wrap(content)
          spacing = attributes['lineSpacing']
          return content if spacing.nil?

          margin = if (expr = bound_value_expr(spacing))
                     "`-${Number(#{expr}) / 2}px`"
                   else
                     "'-#{TailwindMapper.css_px(spacing.to_f / 2)}'"
                   end
          "<span style={{ display: 'block', marginBlock: #{margin} }}>#{content}</span>"
        end

        # The lineHeight swap. Kept out of the class list because line height is
        # a unitless multiplier in the style object, where React reads a bare
        # number as a multiplier rather than pixels.
        def apply_highlight_line_height
          attrs = attributes['highlightAttributes']
          return unless attrs.is_a?(Hash)

          multiple = attrs['lineHeightMultiple']
          return if multiple.nil?

          condition = selected_condition
          return if condition.nil?

          # The same rule as the base: m x the Label's own line (ruling B,
          # see build_style_attr) — at the highlight's font size when it
          # declares one, the font the highlighted line is drawn in.
          line = multiplied_line(attrs['fontSize'] || attributes['fontSize'], multiple)
          if condition == 'true'
            @dynamic_styles['lineHeight'] = line.to_s
            return
          end

          # Unselected with no line declared: the Label's own line, not CSS
          # `normal` (which is the font's own, 18 at 16px — not the 24 every
          # other Label draws).
          base = @dynamic_styles['lineHeight'] || own_line_value(attributes['fontSize'])
          @dynamic_styles['lineHeight'] = "(#{condition} ? #{line} : #{base})"
        end

        # The `selected` state that decides which set is in force. Absent means
        # never highlighted, so no swap is emitted at all.
        def selected_condition
          value = attributes['selected']
          return 'true' if value == true || value == 'true'
          return extract_binding_property(value) if value.is_a?(String) && has_binding?(value)

          nil
        end

        # A label maps its gravity itself (build_class_name): a single-run
        # label is a flex row, not the column TailwindMapper.map_gravity
        # assumes; a clamped or multi-run one is a block, where no flex class
        # does anything.
        def gravity_classes
          []
        end

        # disabledFontColor with a declared `enabled` (false, or bound): as iOS and
        # Android draw it, the disabled colour wins over the base one whenever the
        # label is disabled (ticket 2026-10-23-bound-enabled-disabled-colors-three-faces;
        # it used to be an inline colour for a literal false only, so a bound
        # `enabled` never showed it).
        def disabled_font_color?
          !attributes['disabledFontColor'].nil? && !attributes['enabled'].nil? && attributes['enabled'] != true
        end

        def build_class_name
          classes = [super]
          if disabled_font_color?
            color = attributes['disabledFontColor']
            classes << (bound_state_color_class(color, custom_property: '--jui-disabled-color', prefix: 'aria-disabled:text') ||
                        TailwindMapper.map_color(color, 'aria-disabled:text'))
          end
          classes << aria_disabled_background_class if aria_disabled_background?

          if line_clamped?
            # `line-clamp-N` IS a display utility (`display: -webkit-box`), and
            # the `flex` below is another one at the same specificity. Which
            # wins is decided by their order in the generated stylesheet, not
            # by the order they appear in the class attribute — measured:
            # `.line-clamp-2` at offset 7010, `.flex` at 7130, so flex won and
            # the cap did nothing. The fixture rendered all five lines with
            # `line-clamp-2` sitting right there in the class list.
            #
            # So a clamped label emits NO display utility of its own and lets
            # the clamp keep the box it needs. Same reasoning as the multi-run
            # branch below: vertical centering means nothing once text wraps.
            # Its lines follow gravity across when textAlign is not declared.
            line_align = TailwindMapper.label_gravity_text_align(attributes['gravity'], attributes['textAlign'])
            classes << line_align if line_align
          elsif multi_run_text?
            # partialText / linkable emit one node per run (text, span, text…).
            # As flex items every run becomes its own line box, so the whole
            # paragraph lays out as a single row and stops wrapping — the text
            # after a link shoots off past the column
            # (web-partial-labels-render-inside-a-flex-row). A multi-run label
            # is a paragraph and wants normal block flow; horizontal alignment
            # already arrives from textAlign as text-* via the base converter,
            # and vertical centering means nothing once the text wraps. Its
            # lines follow gravity across when textAlign is not declared
            # (TailwindMapper.label_gravity_text_align).
            classes << 'block'
            line_align = TailwindMapper.label_gravity_text_align(attributes['gravity'], attributes['textAlign'])
            classes << line_align if line_align
          else
            # A single-run label is a flex ROW: `items-*` is its vertical,
            # `justify-*` its horizontal. The vertical is the one gravity names
            # (top / bottom / centerVertical, center), else the middle — the
            # canon's leafOwnFrameChannel default. The horizontal is
            # textAlign's, else the one gravity names (left / right /
            # centerHorizontal, center), else the start. Until jsonui-cli
            # 1.9.0 the base converter also mapped gravity as a COLUMN's
            # (`justify-*` its vertical, `items-*` its horizontal) onto this
            # row, so `right` drew the text at the bottom, `bottom` at the
            # bottom end, and `centerVertical` / `center` in the middle
            # across as well (measured in Chromium, a 44px-tall label) —
            # gravity_classes below keeps that mapping off.
            classes << 'flex'
            classes.concat(TailwindMapper.map_label_gravity(attributes['gravity'], attributes['textAlign']))
            # A bound textAlign reaches the style as `textAlign` (the base
            # converter), which does not move the text of a flex row: its
            # `justify-*` has to come from the binding too. Inline, it wins
            # over gravity's justify-* class as a declared textAlign does.
            # Until jsonui-cli 2.3.28 a bound right / center stayed at the
            # start (measured in Chromium: 0 px left, 188 px right in a 240
            # wide label) and a bound left beside gravity right went right.
            bound_enum_style('justifyContent', attributes['textAlign'],
                             map: declared_table(LABEL_ACROSS_JUSTIFY, 'textAlign'))
          end

          # An empty Label keeps one line of height (user ruling 2026-10-05,
          # attribute_semantics emptyLabelHeight): wrapContent collapsed it to
          # 0 on web, where Android draws one line. An invisible, zero-wide
          # character on the ::before of an element with no content holds
          # the line — not in its text, so a text read still returns "". (No
          # escape in the class: `\00a0` is an octal escape inside the JS
          # string a className can be.)
          classes << "empty:before:content-['x'] empty:before:invisible empty:before:w-0"

          # A word longer than the box breaks inside the box (user ruling
          # 2026-10-05, attribute_semantics labelLongWordBreak): only the word
          # that does not fit is cut at the box's width and carried to the next
          # line — `overflow-wrap: anywhere`; where it breaks may differ per
          # OS. Web let a long URL run past a 200-wide Label (Label/linkable__*
          # and __control/Label__text-5ed92def) where iOS and Android wrap it.
          # A declared lineBreakMode `Char` / `Word` keeps its own rule. The
          # arbitrary property, not `wrap-anywhere`: that utility arrived in
          # Tailwind 4.1, and a 4.0 project would drop it without a word.
          classes << '[overflow-wrap:anywhere]' unless %w[Char Word].include?(attributes['lineBreakMode'])

          # A "\n" in the text is a line break, as iOS and Android draw it
          # (rjui-label-collapses-newlines-in-bound-text): `white-space:
          # normal` folded a bound one into a space. A static literal already
          # breaks through `<br />`; the linkable one gets this class from
          # LinkifyText itself. `lines: 1` keeps its nowrap (`truncate`, and
          # the nowrap a truncating lineBreakMode writes inline).
          static_linkable = attributes['linkable'] && !bound_value_expr(attributes['linkable'])
          classes << 'whitespace-pre-line' unless attributes['lines'] == 1 || static_linkable

          # Line clamp for multiple lines
          #
          # A BOUND cap has no class — `line-clamp-N` needs N at build time —
          # so it goes to the inline style, which is where the utility class
          # expands to anyway. Routed here, before the numeric comparison:
          # `"@{n}" > 0` raised `ArgumentError: comparison of String with 0
          # failed` and took `jui build` down on a layout written the way the
          # SSoT declares the attribute (`["number", "binding"]`, plan 41).
          if has_binding?(attributes['lines'])
            apply_bound_line_clamp(attributes['lines'])
          elsif attributes['lines'] && attributes['lines'] > 0
            if attributes['lines'] == 1
              classes << 'truncate'
            else
              classes << "line-clamp-#{attributes['lines']}"
            end
          end

          # Underline / strikethrough, both faces. Contract:
          # attribute_semantics.json -> textDecoration.
          classes.concat(text_decoration_classes(underline: attributes['underline'],
                                                 strikethrough: attributes['strikethrough']))

          # textTransform — declared `platform: react`; CSS text-transform is the
          # web's own capability, and `none` is the initial value, so it is
          # spelled out rather than omitted (a style block may have set another).
          case attributes['textTransform'].to_s
          when 'uppercase' then classes << 'uppercase'
          when 'lowercase' then classes << 'lowercase'
          when 'capitalize' then classes << 'capitalize'
          when 'none' then classes << 'normal-case'
          end

          # Cursor pointer for clickable items
          classes << 'cursor-pointer' if tap_handler?(attributes['onClick'], attributes['onclick'])

          # Linkable text. The class is shared by both arms of the runtime
          # branch above, so a bound value decides it at runtime too.
          classes << 'cursor-pointer' if bound_flag_style('cursor', attributes['linkable'], on: 'pointer')

          finalize_classes(classes)
        end

        def build_style_attr
          # Call parent to initialize @dynamic_styles
          super

          # Line spacing / line height. `lineHeight` is declared
          # `platform: react` and is the CSS property directly, in px — the
          # cross-platform spellings are the multiplier and the extra spacing, so
          # they take precedence over the web-only literal.
          #
          # Both cross-platform spellings used to assume a number. A bound
          # `lineHeightMultiple` was written into the style object verbatim,
          # so the emitted file contained `lineHeight: @{v}` and did not
          # compile at all; a bound `lineSpacing` went through `.to_f`, which
          # is 0.0 for a string, and every one of them froze on a 1.0
          # multiplier. The arithmetic moves into the emitted expression.
          line_height_multiple = attributes['lineHeightMultiple']
          line_spacing = attributes['lineSpacing']
          #
          # User ruling B (2026-10-05, attribute_semantics
          # lineHeightMultipleBase / lineSpacingBetween): the line they act on
          # is L, the line of a Label that declares no line height — on web
          # the line its font size's class brings, else the stylesheet's 1.5
          # (own_line).
          # lineHeightMultiple makes each line m x L (it multiplied the font
          # size: 3 lines at 1.8 drew 86.4 where 129.6 is declared);
          # lineSpacing adds s BETWEEN lines only, L x n + s x (n - 1) (it
          # gave every line s / 2 above and below as well: 96 for 104). The
          # last line's spacing is taken back by the text's wrapper
          # (line_spacing_wrap).
          size = attributes['fontSize']
          line = own_line(size)
          if (multiple_expr = bound_value_expr(line_height_multiple))
            @dynamic_styles['lineHeight'] = if line == DEFAULT_LINE_HEIGHT.to_s
                                              "#{DEFAULT_LINE_HEIGHT} * Number(#{multiple_expr})"
                                            else
                                              "`calc(#{line} * ${Number(#{multiple_expr})})`"
                                            end
          elsif line_height_multiple
            @dynamic_styles['lineHeight'] = multiplied_line(size, line_height_multiple)
          elsif line_spacing
            spacing_expr = bound_value_expr(line_spacing)
            line_em = line == DEFAULT_LINE_HEIGHT.to_s ? "#{line}em" : "#{line} * 1em"
            @dynamic_styles['lineHeight'] = if spacing_expr
                                              "`calc(#{line_em} + ${Number(#{spacing_expr})}px)`"
                                            else
                                              "'calc(#{line_em} + #{TailwindMapper.css_px(line_spacing)})'"
                                            end

          elsif attributes['lineHeight']
            @dynamic_styles['lineHeight'] = "'#{TailwindMapper.rem(attributes['lineHeight'])}'"
          end

          # A highlight lineHeightMultiple. Line height is a unitless multiplier
          # here, not a class, so unlike the font attributes it swaps through the
          # style object; `normal` is the CSS initial value, i.e. "the font's own".
          apply_highlight_line_height

          # edgeInset (Label internal padding)
          if attributes['edgeInset']
            edge_inset = attributes['edgeInset']
            if edge_inset.is_a?(Array)
              case edge_inset.length
              when 1
                @dynamic_styles['padding'] = rem_shorthand(edge_inset[0])
              when 2
                @dynamic_styles['padding'] = rem_shorthand(edge_inset[0], edge_inset[1])
              when 3
                @dynamic_styles['padding'] = rem_shorthand(edge_inset[0], edge_inset[1], edge_inset[2])
              when 4
                @dynamic_styles['padding'] = rem_shorthand(edge_inset[0], edge_inset[1], edge_inset[2], edge_inset[3])
              end
            elsif has_binding?(edge_inset)
              @dynamic_styles['padding'] = rem_shorthand(edge_inset)
            elsif edge_inset.is_a?(String) && edge_inset.include?('|')
              # Each part a number as written: '1.5' keeps its fraction (it was `.to_i`).
              parts = edge_inset.split('|').map { |part| Float(part.strip, exception: false) || part.to_i }
              @dynamic_styles['padding'] = "'#{parts.map { |p| TailwindMapper.rem(p) }.join(' ')}'"
            else
              # A number keeps its fraction (1.5 -> 0.09375rem); it was `.to_i`.
              @dynamic_styles['padding'] = "'#{TailwindMapper.rem(edge_inset.is_a?(Numeric) ? edge_inset : edge_inset.to_i)}'"
            end
          end

          # textShadow — canonical object {color, blur, offset: [x, y]}
          # (UIKit SJUILabel requires all three; same contract here). Theme
          # colour names resolve through the generated --color-* variables.
          shadow = attributes['textShadow']
          shadow_style = text_shadow_style(shadow)
          @dynamic_styles['textShadow'] = shadow_style if shadow_style

          # lineBreakMode (truncation)
          #
          # `Char` and `Word` are WRAP modes, not truncation — they had no
          # branch and fell through to the clipping below, which handed them
          # `overflow: hidden` plus `white-space: nowrap`. Nowrap defeats
          # wrapping outright, so the two values that ask for MORE wrapping
          # were the two that got none. Only the truncating modes clip.
          case attributes['lineBreakMode']
          when 'Char'
            @dynamic_styles['wordBreak'] = "'break-all'"
          when 'Word'
            @dynamic_styles['overflowWrap'] = "'break-word'"
          when 'Head', 'Middle', 'Tail', 'Clip'
            # These choose HOW the last allowed line is cut; they do not mean
            # one line. `lines` alone sets the count, so with no cap the text
            # wraps and nothing is cut (user ruling 2026-10-05,
            # attribute_semantics lineBreakModeLines): web drew one line (24)
            # where Android wrapped (120).
            return style_attr_for(@dynamic_styles) unless line_cap?

            # CSS has no native middle truncation; ellipsis is the fallback.
            @dynamic_styles['textOverflow'] = "'ellipsis'"
            if attributes['lineBreakMode'] == 'Head'
              @dynamic_styles['direction'] = "'rtl'"
              @dynamic_styles['textAlign'] = "'left'"
            end
            @dynamic_styles['overflow'] = "'hidden'"
            # A bound cap is multi-line as far as this decision goes — the
            # runtime number decides how many, and `nowrap` would defeat any
            # cap above one. Tested before the comparison for the same reason
            # as the clamp above: `"@{n}" > 1` raises.
            @dynamic_styles['whiteSpace'] = "'nowrap'" unless multiline_cap?
          end

          # autoShrink / minimumScaleFactor are fitted at runtime by the
          # `@/generated/autoShrink` helper, which the generator hoists a ref
          # and an effect for (ReactGenerator#auto_shrink_effect). Nothing is
          # written into the style object here.
          #
          # It used to emit `min(<size>px, max(<size * factor>px, 1vw))`. That
          # reads like a shrink and is not one: it sizes text against the
          # VIEWPORT, which is unrelated to whether the text fits its box. A
          # 16px Label rendered at 8px on a 375px-wide phone, and on anything
          # wide enough the 1vw term outran both floors so minimumScaleFactor
          # changed nothing at all (measured: fixture and control both computed
          # 10.24px at a 1024px viewport, 0 differing px — plan 51-A).

          # One renderer for every converter (BaseConverter#style_attr_for):
          # the SPREAD sentinel and the `React.CSSProperties` assertion a
          # custom-property key needs are handled in ONE place. Six converters
          # had hand-copied this loop, and four of the copies had lost the
          # assertion — which only surfaced when a bound colour started
          # writing `--jui-*` keys and the host's tsc rejected them.
          style_attr_for(@dynamic_styles)
        end

        private

        # Whether the line cap allows more than one line. A bound cap counts:
        # its value is not known here, and treating it as single-line would
        # emit `white-space: nowrap` that defeats whatever the runtime asks
        # for.
        # A cap on the line count: a bound `lines`, or a number above 0.
        def line_cap?
          lines = attributes['lines']
          return true if has_binding?(lines)

          lines.is_a?(Numeric) && lines > 0
        end

        def multiline_cap?
          lines = attributes['lines']
          return true if has_binding?(lines)

          !!lines && lines > 1
        end

        # The inline-style form of `line-clamp-N` for a cap that only exists
        # at runtime. These four declarations are what the Tailwind utility
        # expands to, so a bound cap renders the same way a static one does.
        def apply_bound_line_clamp(value)
          @dynamic_styles['display'] = "'-webkit-box'"
          @dynamic_styles['WebkitBoxOrient'] = "'vertical'"
          @dynamic_styles['WebkitLineClamp'] = unwrap_jsx_braces(convert_binding(value))
          @dynamic_styles['overflow'] = "'hidden'"
        end

        # Render text with partial attributes.
        #
        # The partials are handed to the generated `partialText` helper and
        # applied at RUNTIME, against the resolved string. Slicing here at
        # build time could not support a pattern range or a localized text,
        # and iOS/Android have always done this at runtime.
        def render_partial_attributes(indent, id_attr, class_attr, style_attr, onclick_attr, testid_attr, tag_attr)
          text_expr = text_runtime_expression(attributes['text'] || '')
          specs = build_partial_specs(attributes['partialAttributes'])

          lines = []
          lines << "#{indent_str(indent)}<span#{id_attr}#{class_attr}#{style_attr}#{onclick_attr}#{testid_attr}#{tag_attr}>"
          # The runs go in the lineSpacing block as the plain text does
          # (line_spacing_wrap): through jsonui-cli 2.5.51 they did not, and a
          # Label with partialAttributes kept the half spacing above its first
          # line and below its last — one spacing taller than the same Label
          # without them.
          lines << "#{indent_str(indent + 2)}#{line_spacing_wrap("{partialText(#{text_expr}, #{specs})}")}"
          lines << "#{indent_str(indent)}</span>"
          lines.join("\n")
        end

        # A STATIC color is deliberately NOT emitted inline: it goes through
        # build_partial_class -> TailwindMapper.map_color, the same route the
        # main fontColor path takes. L1 normalization rewrites a palette hex
        # to its TOKEN name (#2563EB -> accent), and a token is not a CSS
        # color — `style: { color: 'accent' }` is silently ignored by the
        # browser, so the text simply came out unstyled.
        #
        # A BINDING is the exception, and for the same reason. There is no
        # class name to compute at build time: `map_color` saw `@{x}`, found
        # no such key in colors.json, warned once per layout and emitted
        # `text-@{x}` — a dead class, plus a [WARN] on every build. It goes
        # through `color_style_expr`, which resolves the palette key at
        # RUNTIME, exactly as the top-level fontColor on this same Label
        # already did. The token problem above is what that helper exists to
        # solve, so the inline style is safe here and only here.
        def build_partial_style(partial)
          styles = []
          styles << "fontSize: '#{TailwindMapper.font_size_css(partial['fontSize'], **font_scale_opts)}'" if partial['fontSize']
          styles << "fontWeight: '#{partial['fontWeight']}'" if partial['fontWeight']
          styles << "color: #{color_style_expr(partial['fontColor'])}" if has_binding?(partial['fontColor'])
          styles.join(', ')
        end

        #: lineStyle -> the utilities that draw it. `Single` is spelled out
        #: rather than omitted for the same reason `textTransform: none` is: a
        #: style block may have set something else on the element.
        TEXT_DECORATION_STYLES = {
          'single' => %w[decoration-solid],
          'double' => %w[decoration-double],
          'thick' => %w[decoration-solid decoration-2]
        }.freeze

        # Classes for one element's underline / strikethrough declarations.
        # Both faces: a truthy scalar draws the plain line, an object draws the
        # line it describes, and `lineStyle: "None"` draws nothing. The whole
        # ruling lives in attribute_semantics.json -> textDecoration.
        #
        # A Hash is truthy in Ruby, which is why the presence test this
        # replaces drew a line for `{lineStyle: "None"}` too.
        # The two declarations arrive as keywords rather than being read out of
        # a hash inside the loop: `attributes['underline']` has to appear
        # LITERALLY in converter source or neither the consumed-attribute spec
        # nor conformance/coverage.py can see the read, and an implemented
        # attribute reads as a coverage gap.
        def text_decoration_classes(underline:, strikethrough:, element_level: true)
          classes = []
          lines = []
          { 'underline' => [underline, 'underline'],
            'strikethrough' => [strikethrough, 'line-through'] }.each do |attr, (spec, line_class)|
            next unless decoration_drawn?(spec)

            lines << line_class
            next unless spec.is_a?(Hash)

            classes.concat(TEXT_DECORATION_STYLES[JsonUIShared::EnumSpelling.lowered(spec['lineStyle'], 'Label', %w[underline lineStyle]).to_s] || [])
            # An absent colour means "do not modify" — the line inherits the
            # text colour, which is what CSS does with no decoration-color.
            if spec['color']
              bound = element_level &&
                      bound_state_color_class(spec['color'], custom_property: "--jui-#{attr}-color",
                                                             prefix: 'decoration')
              classes << (bound || TailwindMapper.map_color(spec['color'], 'decoration'))
            end
            # lineOffset is declared on underline only, and strikethrough must
            # not invent one.
            offset = spec['lineOffset']
            classes << "underline-offset-[#{TailwindMapper.rem(offset)}]" if attr == 'underline' && offset.is_a?(Numeric)
          end

          # `underline` and `line-through` are two utilities writing ONE CSS
          # property, so a Label asking for both would keep whichever the
          # stylesheet happens to order last. The pair goes through the style
          # object, where both survive — except inside partialAttributes, whose
          # ranges are styled by class only (a span per range, no style object
          # of its own), so there the arbitrary property is the way to say it.
          if lines.length > 1
            if element_level
              @dynamic_styles['textDecorationLine'] = "'#{lines.join(' ')}'"
            else
              classes << "[text-decoration-line:#{lines.join('_')}]"
            end
          else
            classes.concat(lines)
          end

          classes.reject { |c| c.nil? || c.to_s.empty? }
        end

        # Is a line drawn at all? Absent / false / the one object value that
        # means "nothing" draw none; everything else draws.
        def decoration_drawn?(spec)
          return false if spec.nil? || spec == false || spec == 'false'
          # `lineStyle` by its declared spelling (Label.underline / .strikethrough
          # .lineStyle — the same four, Single / Double / Thick / None), case and
          # all (1.9.0): an undeclared one is the default, a single line.
          return JsonUIShared::EnumSpelling.lowered(spec['lineStyle'], 'Label', %w[underline lineStyle]) != 'none' if spec.is_a?(Hash)

          true
        end

        def build_partial_class(partial)
          classes = []
          # Same color resolution as the main fontColor / background path:
          # a palette TOKEN becomes a Tailwind class, an off-palette name is
          # reported once. Emitting the raw value inline would produce
          # `color: 'accent'`, which no browser understands.
          # A bound color has no class: it is resolved at runtime in
          # build_partial_style. Handing `@{x}` to map_color made it a
          # colors.json miss, which warned and emitted a dead `text-@{x}`.
          if partial['fontColor'] && !has_binding?(partial['fontColor'])
            classes << TailwindMapper.map_color(partial['fontColor'], 'text')
          end
          # `background` is NOT read: the SSoT declares no such key under
          # partialAttributes (Label and Button both list font, fontColor,
          # fontSize, lineBreakMode, lineHeightMultiple, lineSpacing,
          # onClick/onclick, range, textAlign, textShadow, underline), the
          # validator already reports `Unknown property`, iOS never
          # implemented it, and no consumer layout uses it. Web reading it
          # was a divergent reimplementation of an attribute that does not
          # exist. Ruled 2026-09-07.
          # partialAttributes[].underline carries the same two faces as the
          # component-level attribute (attribute_semantics -> textDecoration).
          classes.concat(text_decoration_classes(underline: partial['underline'],
                                                 strikethrough: partial['strikethrough'],
                                                 element_level: false))
          classes << 'cursor-pointer' if JsonUIShared::TapAccessibility.range_handler(partial)
          classes.reject { |c| c.nil? || c.empty? }.join(' ')
        end

        # Render linkable text: both shapes (literal and bound) route through
        # the LinkifyText built-in, whose RUNTIME detection is what makes the
        # declared URL/phone auto-linking work for bound text at all — a
        # build-time split can only ever see literal strings
        # (rjui-label-linkable-binding-renders-raw). URL/phone regexes, tel:
        # sanitization and newline preservation live in the template so both
        # shapes share one implementation and cannot drift.
        #
        # With lineSpacing, the Label is the plain shape's span and the links
        # go in its lineSpacing block (line_spacing_wrap), so the half spacing
        # above the first line and below the last is taken back as it is for
        # plain text. Through jsonui-cli 2.5.51 a linkable Label with
        # lineSpacing was one spacing taller than the same Label without
        # linkable. Without lineSpacing the shape is unchanged.
        def render_linkable_text(indent, id_attr, class_attr, style_attr, onclick_attr, testid_attr, tag_attr)
          unless attributes['lineSpacing'].nil?
            links = "<LinkifyText#{linkify_text_prop}#{link_color_prop} />"
            return "#{indent_str(indent)}<span#{id_attr}#{class_attr}#{style_attr}#{onclick_attr}#{testid_attr}#{tag_attr}>#{line_spacing_wrap(links)}</span>"
          end

          "#{indent_str(indent)}<LinkifyText#{id_attr}#{class_attr}#{style_attr}#{onclick_attr}#{testid_attr}#{tag_attr}#{linkify_text_prop}#{link_color_prop} />"
        end

        # tintColor is the links' colour (the accent of the operable parts —
        # 1.9.0), as `.tint` colours them on iOS.
        def link_color_prop
          tint = attributes['tintColor']
          tint ? " linkColor={#{color_style_expr(tint)}}" : ''
        end

        # The text prop for LinkifyText: strings.json key, bound expression
        # (whole-value or interpolated), or escaped literal — the same
        # resolution ladder the plain-text path walks.
        def linkify_text_prop
          text = attributes['text'] || ''
          if (resolved = resolve_display_text(text))
            " text=#{resolved}"
          elsif has_binding?(text)
            " text={#{bound_value_expr(text)}}"
          else
            " text={`#{JsonUIShared::StringLiterals.ts_template_body(text)}`}"
          end
        end

        # The hint as a JSX child: as it is unless JSX reads something in it
        # (StringLiterals::JSX_TEXT_SPECIAL), else the {`…`} form it has always
        # been written in, its body escaped by StringLiterals.ts_template_body.
        def escape_jsx_text(text)
          return text unless text.is_a?(String)
          return text unless text.match?(JsonUIShared::StringLiterals::JSX_TEXT_SPECIAL)

          "{`#{JsonUIShared::StringLiterals.ts_template_body(text)}`}"
        end
      end
    end
  end
end
