# frozen_string_literal: true

require_relative 'base_converter'
require_relative '../image_modes'
require_relative '../../core/layout_path'

module RjuiTools
  module React
    module Converters
      class SelectBoxConverter < BaseConverter
        def convert(indent = 2)
          # Date picker mode: selectItemType "Date", as declared (the SSoT enum
          # is ["Normal", "Date"]; every path compares it as written, and the
          # validator names any other value). It was compared downcased here,
          # so "date" drew a date input on web and a list on the codegens.
          return generate_date_picker(indent) if date_picker?

          class_name = build_class_name
          box_classes = []
          box_styles = {}
          if @caret_svg
            box_classes, control_classes = split_layout_classes(class_name)
            class_name = (control_classes + ['w-full']).join(' ')
            box_styles = take_box_styles!
          end
          style_attr = build_style_attr
          id_attr = build_id_attr
          testid_attr = build_testid_attr + build_aria_label_attr
          tag_attr = build_tag_attr
          items = attributes['items'] || []

          value_attr = build_value_attr
          on_change = build_on_change
          disabled_attr = build_disabled_attr

          jsx = if items.is_a?(String) && has_binding?(items)
            generate_dynamic_select(indent, id_attr, class_name, style_attr, testid_attr, tag_attr, value_attr, on_change, disabled_attr, items)
          else
            generate_static_select(indent, id_attr, class_name, style_attr, testid_attr, tag_attr, value_attr, on_change, disabled_attr, items)
          end

          wrap_with_visibility(wrap_in_caret_box(jsx, indent, box_classes, box_styles), indent)
        end

        protected

        # A text input keeps a CSS border: its text stays clear of its own
        # frame, and its focus ring is the outline (BaseConverter#
        # border_draws_over_content?).
        def border_draws_over_content?
          false
        end

        def build_class_name
          classes = [super]

          # Default select styling
          classes << 'border'
          # 8px when no cornerRadius is declared, as on iOS and Android (the requester's ruling
          # 2026-11-15, ticket jui-button-default-corner-radius-differs; it was rounded-md, 6px).
          # Only then: Tailwind writes rounded-* in name order, so beside a declared rounded /
          # rounded-2xl / rounded-[Npx] this one came later and drew 8 over the declaration
          # (ticket rjui-selectbox-default-corner-overrides-declared).
          classes << 'rounded-lg' if attributes['cornerRadius'].nil?
          # The left side's default; the right side is the caret's (apply_caret_attributes).
          classes << default_paddings(left: 'pl-3', all: 'pl-3')
          classes << 'bg-white' unless attributes['background']
          classes << 'cursor-pointer'
          classes << 'outline-none'
          # The focus sign is the ring outside the border, as a TextField's: a border colour of the layout's (fixed or
          # bound, an error colour a VM sets) stays while it has focus. Without one, the border turns the ring's blue too,
          # as it always did.
          classes << 'focus:ring-2 focus:ring-blue-500'
          classes << 'focus:border-blue-500' unless attributes['borderColor']

          # Border color
          # A bound one is the base's (css_border_classes: a custom property
          # and its class); handed to map_color it was read as a colour name.
          border_color = attributes['borderColor']
          classes << TailwindMapper.map_color(border_color, 'border') if border_color && !has_binding?(border_color)

          # fontColor and fontSize are emitted by base_converter already; this
          # converter used to emit them a second time, which put two `text-*`
          # classes on the element and, when `fontFamily` routed the spec through
          # Configuration.Font.resolve, re-added the size class the base had
          # deliberately dropped.
          #
          # `labelAttributes` is the same style object Label takes, and on a
          # <select> the closed-state text IS the label — so it styles this
          # element, and it wins over the component-level keys (the precedence
          # Toggle already uses).
          #
          # It has to REPLACE, not append: Tailwind spells colour and font size
          # both with `text-`, and two `text-*` classes have no defined winner —
          # precedence comes from stylesheet order, not from the order they
          # appear in the class list.
          classes = apply_label_attributes(classes)

          # A multi-select is a list box: it has no closed state, so the arrow
          # gutter and the pointer cursor are both wrong.
          if multiple_select?
            classes.reject! { |c| c == 'cursor-pointer' || c == 'pl-3' }
            classes << default_paddings(right: 'pr-3', left: 'pl-3', all: 'px-3')
          end

          # caretAttributes: present → the native arrow goes and the caret is
          # redrawn from the object; absent → nothing here changes.
          classes = apply_caret_attributes(classes)

          # Hint/placeholder color for when no value is selected.
          #
          # This was read and then thrown away unless `selectedValue` was a
          # binding: the class swap below is the only consumer, and it only
          # exists when there is a runtime condition to swap on. A declared
          # hintColor on a plain select reached nothing at all, which is the
          # C0 finding. The placeholder <option> now carries it too, so the
          # attribute is read in both shapes.
          #
          # A BOUND colour cannot be a palette class either — `text-@{v}`
          # matches nothing — so it rides a custom property. It has to be
          # recorded here, in build_class_name, which owns @dynamic_styles and
          # runs before the style attribute is rendered.
          hint_color = attributes['hintColor']
          @select_hint_color = hint_color || 'gray-400'
          @declared_hint_color = hint_color
          @select_hint_class =
            if selected_value_bound?
              bound_state_color_class(hint_color, custom_property: '--jui-hint-color', prefix: 'text') ||
                "text-#{@select_hint_color}"
            else
              # No runtime condition to swap on, so the class is never emitted
              # — registering the custom property would leave dead style.
              "text-#{@select_hint_color}"
            end

          # …with one exception: CSS can express "the placeholder row is the
          # selected one" without any runtime state. Without this the CLOSED
          # control — the only state a non-interacting user ever sees — paints
          # the prompt in the inherited colour whatever hintColor said, because
          # an <option>'s own colour reaches the dropdown popup and nothing
          # else. Measured: the conformance select renders byte-identical to
          # its control with hintColor declared (51-A).
          closed_hint = closed_state_hint_class
          classes << closed_hint if closed_hint

          # Disabled state. The binding form used to push a `${...}` into the
          # class list, which finalize_classes split on whitespace and, when no
          # value binding made the className a template literal, left inside a
          # plain className="…" — React rendered the expression as literal text.
          # It is a runtime expression now (build_select_class_attr). The
          # functional half, the real `disabled` attribute, was never affected.
          if attributes['enabled'] == false
            classes << 'cursor-not-allowed'
          end
          # disabledBackground on the control itself, the list's <select> and the date's <input> (both take `disabled`);
          # without one the box keeps its background.
          if (attributes['enabled'] == false || has_binding?(attributes['enabled'])) && (disabled_bg = attributes['disabledBackground'])
            classes << (bound_state_color_class(disabled_bg, custom_property: '--jui-disabled-bg', prefix: 'disabled:bg') ||
                        TailwindMapper.map_color(disabled_bg, 'disabled:bg'))
          end

          finalize_classes(classes)
        end

        private

        def label_attributes
          attrs = attributes['labelAttributes']
          attrs.is_a?(Hash) ? attrs : {}
        end

        def apply_label_attributes(classes)
          label = label_attributes
          return classes if label.empty?

          if (color = label['fontColor'])
            classes = drop_class(classes, TailwindMapper.map_color(attributes['fontColor'], 'text')) if
              attributes['fontColor'] && !has_binding?(attributes['fontColor'])
            classes << TailwindMapper.map_color(color, 'text')
          end

          if (size = label['fontSize'])
            if attributes['fontSize']
              TailwindMapper.map_font_size(attributes['fontSize'], **font_scale_opts).split(' ').each do |token|
                classes = drop_class(classes, token)
              end
            end
            classes << TailwindMapper.map_font_size(size, **font_scale_opts)
          end

          if (align = label['textAlign'])
            classes = drop_class(classes, TailwindMapper.map_text_align(attributes['textAlign'])) if
              attributes['textAlign']
            align_class = TailwindMapper.map_text_align(align)
            classes << align_class unless align_class.empty?
          end

          # map_font discriminates a weight name from a family alias, the same
          # way the component-level `font` is resolved.
          if (font = label['font'])
            classes = drop_class(classes, TailwindMapper.map_font(attributes['font'])) if attributes['font']
            font_class = TailwindMapper.map_font(font)
            classes << font_class if font_class && !font_class.empty?
          end

          classes
        end

        # The class list starts life as a single joined string from super, so a
        # replacement has to rewrite that string token by token.
        def drop_class(classes, token)
          return classes if token.nil? || token.to_s.empty?

          classes.map do |entry|
            entry.is_a?(String) && entry.include?(' ') ?
              entry.split(' ').reject { |c| c == token }.join(' ') :
              entry
          end.reject { |entry| entry == token }
        end

        # `multiple` is declared `platform: react` — a list box is a web-only
        # control shape, and the value it reports is an array, not a string.
        def multiple_select?
          attributes['multiple'] == true || attributes['multiple'] == 'true'
        end

        # --- caretAttributes ---------------------------------------------------
        #
        # The browser paints a native <select>'s arrow at an inset nothing in
        # CSS can move: `pr-8` is the TEXT's escape width, not the arrow's
        # position. That is the observation this object was promoted for — an
        # arrow stuck to the trailing edge with no key that pushes it in.
        #
        # From 2.5.35 the caret is drawn whether or not the object is there
        # (the three faces' one caret, ruling 2026-11-13; apply_caret_attributes):
        # `appearance-none` removes the native arrow (and a date input's
        # calendar mark) and the caret is drawn as background layers on the
        # element itself:
        #
        #   layer 1  the glyph — an inline-SVG chevron by default, `src` if given
        #   layer 2  the `background` box, a solid two-stop gradient, only when
        #            `background` is declared
        #
        # Both layers share one position (`right <rightMargin>px center`) and
        # one size (`<width>px <height>px`), so the box IS the caret's own
        # width × height and never the select's. A pseudo-element would need a
        # stylesheet the codegen does not own; a wrapper <span> would move the
        # element the id / testId / value binding land on.
        #
        # tintColor reaches the default glyph as its stroke. A raster `src` is
        # drawn as-is: the web has no "template image", and recolouring a
        # bitmap needs mask-image, which would paint over the background box.
        # A colors.json key resolves through ColorManager at runtime (the path
        # color_style_expr already takes), which turns the value into a
        # template literal; a CSS literal is baked in.
        #
        # The list box (`multiple`) has no closed-state caret and is out. A
        # bound width/height/rightMargin is not resolved here and falls to the
        # default.
        #
        # Known limit: a gradient `background` on the select itself lands in
        # `@dynamic_styles['background']` (the shorthand), and a shorthand plus
        # `backgroundImage` on one element has one winner in key order. That
        # combination has no fixture and is left as it falls.
        CARET_DEFAULT_SIZE = 16
        CARET_DEFAULT_TINT = '#000000'
        # colorScheme: "dark" is the web's key for a SelectBox on a dark
        # background (attribute_definitions: the native date picker icon's
        # visibility). The browser's own arrow and calendar mark followed it;
        # from 2.5.35 the library draws the caret instead, so the caret's
        # default tint follows it the same way (ticket
        # rjui-selectbox-color-scheme-dark-lost-with-the-library-caret).
        CARET_DARK_SCHEME_TINT = '#FFFFFF'
        CARET_TEXT_GAP = 8
        CARET_CHEVRON_PATH = 'M6 9l6 6 6-6'

        # The trailing edge to the caret's box when neither caretAttributes nor
        # the layout says (the three faces' default).
        CARET_DEFAULT_RIGHT = 12

        # The layout's right padding, in the order the three faces apply them
        # (the default, then padding, then paddings, then the side's own key),
        # or the default. A bound value is not resolved here and the default
        # stands for it.
        def declared_right_padding
          a = attributes
          right = CARET_DEFAULT_RIGHT
          right = caret_px(a['padding'], right) if a['padding'].is_a?(Numeric) || a['padding'].to_s.match?(/\A\d+(\.\d+)?\z/)
          if (list = a['paddings']).is_a?(Array) && !list.empty?
            value = case list.size
                    when 1 then list[0]
                    when 2, 3 then list[1]
                    else list[1]
                    end
            right = caret_px(value, right)
          elsif a['paddings'].is_a?(Numeric)
            right = caret_px(a['paddings'], right)
          end
          side = a['rightPadding'] || a['paddingRight'] || a['paddingEnd']
          right = caret_px(side, right) unless side.nil?
          right
        end

        def caret_attributes
          caret = attributes['caretAttributes']
          caret.is_a?(Hash) ? caret : nil
        end

        def date_picker?
          attributes['selectItemType'] == 'Date'
        end

        # The select's own padding — none above and below (the default the
        # three faces share, ruling 2026-11-13: the text's own line is its
        # height), 12 on the left, 32 on the right for the arrow — on the sides
        # the layout does not pad. Every side's class
        # was written whatever the layout said, and one value (`padding: 10`,
        # Tailwind's p-) comes before py- / pl- / pr- in the stylesheet, so the
        # layout's padding lost on all four sides (ticket kjui-selectbox-fixed-
        # 56dp-ignores-wrap-content-height, the web's part). Nothing declared:
        # the classes as they were (`all`).
        def default_paddings(all:, top: nil, right: nil, bottom: nil, left: nil)
          declared = declared_padding_sides
          return all if declared.empty?

          { top: top, right: right, bottom: bottom, left: left }
            .reject { |side, cls| cls.nil? || declared.include?(side) }.values.join(' ')
        end

        # The sides the layout pads, by any of the padding spellings the base
        # converter writes (one value or an array, a side's own key, start /
        # end, insets).
        def declared_padding_sides
          a = attributes
          sides = []
          sides.concat(%i[top right bottom left]) if a['padding'] || a['paddings'] || a['insets']
          sides.concat(%i[left right]) if a['insetHorizontal']
          sides << :top if a['topPadding'] || a['paddingTop']
          sides << :right if a['rightPadding'] || a['paddingRight'] || a['paddingEnd']
          sides << :bottom if a['bottomPadding'] || a['paddingBottom']
          sides << :left if a['leftPadding'] || a['paddingLeft'] || a['paddingStart']
          sides.uniq
        end

        # The caret, drawn by the library on every closed SelectBox and Date
        # (ruling 2026-11-13: the three faces draw one 16 x 16 chevron box,
        # centred vertically, `right` from the trailing edge, and keep 8
        # between the text and the box). The browser's own arrow and the date
        # input's calendar mark are removed. caretAttributes replaces any of
        # it: width / height are the box, rightMargin the edge-to-box distance
        # (over the layout's right padding), src the glyph. The list box has
        # no caret.
        def apply_caret_attributes(classes)
          return classes if multiple_select?

          caret = caret_attributes || {}
          width = caret_px(caret['width'], CARET_DEFAULT_SIZE)
          height = caret_px(caret['height'], CARET_DEFAULT_SIZE)
          right = caret.key?('rightMargin') ? caret_px(caret['rightMargin'], CARET_DEFAULT_RIGHT) : declared_right_padding

          classes << 'appearance-none'
          classes << '[&::-webkit-calendar-picker-indicator]:hidden' if date_picker?

          # The default glyph is an inline <svg> drawn over the box (caret_svg): its stroke is currentColor, so it
          # follows the text colour and whatever makes it (a theme's dark mode, a binding) at runtime, as the
          # browser's own arrow did up to 2.5.34 (ticket rjui-selectbox-caret-fixed-black-ignores-theme-dark-mode).
          # A raster `src` and the box's `background` stay background layers of the control.
          @caret_svg = caret['src'] ? nil : { width: width, height: height, right: right, tint: caret['tintColor'] }
          layers = caret['src'] ? caret_glyph_layer(caret) : []
          layers += [[:lit, ', ']] unless layers.empty? || caret['background'].nil?
          layers += caret_box_layer(caret['background']) if caret['background']

          unless layers.empty?
            @dynamic_styles['backgroundImage'] = js_string_expr(layers)
            @dynamic_styles['backgroundRepeat'] = "'no-repeat'"
            @dynamic_styles['backgroundPosition'] = "'right #{right}px center'"
            @dynamic_styles['backgroundSize'] = "'#{width}px #{height}px'"
          end
          # The text's escape width follows the caret. The fixed `pr-8` (32px)
          # would put a 32px caret at rightMargin 24 straight over the text.
          @dynamic_styles['paddingRight'] = "'#{right + width + CARET_TEXT_GAP}px'"
          classes
        end

        # --- the caret's box ------------------------------------------------------
        # The control sits in a box that takes its place in the layout (its size, margins, flex, position, the size
        # classes' responsive forms and the custom properties they read); the control fills the box, and the default
        # caret is an <svg> placed over the control's trailing edge, stroked with currentColor. The control keeps its
        # id, testID, label and every handler: tests and screen readers reach it as before (the orchestrator's ruling
        # 2026-11-14).
        LAYOUT_CLASS = /\A-?(?:w|h|min-w|min-h|max-w|max-h|size|m|mx|my|mt|mr|mb|ml|ms|me|grow|shrink|basis|self|justify-self|place-self|order|col|row|top|bottom|left|right|inset|inset-x|inset-y|z)(?:-|\z)|\A(?:flex-(?:1|auto|initial|none|\d+|\[.*\])|grow|shrink|absolute|relative|fixed|sticky|static|hidden|invisible|visible|collapse)\z/
        LAYOUT_PROPERTY = /\A(?:width|height|min-width|min-height|max-width|max-height|margin(?:-\w+)?|flex(?:-\w+)?|align-self|justify-self|place-self|order|grid-(?:area|column|row)(?:-\w+)?|position|top|bottom|left|right|inset|z-index|visibility)\z/
        LAYOUT_STYLE_KEYS = %w[width height minWidth minHeight maxWidth maxHeight margin marginTop marginBottom marginLeft
                               marginRight marginInline marginBlock flex flexGrow flexShrink flexBasis alignSelf
                               justifySelf placeSelf order gridArea gridColumn gridRow position top bottom left right
                               inset zIndex visibility].freeze

        # A class's base, past its variants (`lg:`, `landscape:`, `hover:` ...); `[prop:value]` is its property.
        def layout_class?(token)
          base = token.sub(/\A(?:[^:\[\]]+:)+/, '')
          if (prop = base[/\A\[([a-z-]+):/, 1])
            return LAYOUT_PROPERTY.match?(prop)
          end
          LAYOUT_CLASS.match?(base)
        end

        # [the box's classes, the control's]
        def split_layout_classes(class_name)
          tokens = class_name.split(/\s+/).reject(&:empty?)
          [tokens.select { |t| layout_class?(t) }, tokens.reject { |t| layout_class?(t) }]
        end

        # The inline styles the box takes: the layout keys and every custom property (they inherit, so the control
        # still reads them).
        def take_box_styles!
          return {} unless @dynamic_styles

          taken = @dynamic_styles.select { |key, _| LAYOUT_STYLE_KEYS.include?(key.to_s) || key.to_s.start_with?('--') }
          taken.each_key { |key| @dynamic_styles.delete(key) }
          taken
        end

        def box_style_attr(styles)
          return '' if styles.empty?

          pairs = styles.map { |key, value| format_dynamic_style_pair(key, value) }
          cast = styles.keys.any? { |k| k.to_s.start_with?('--') } && typescript? ? ' as React.CSSProperties' : ''
          " style={{ #{pairs.join(', ')} }#{cast}}"
        end

        # The colour the caret is stroked in: caretAttributes.tintColor, else the text's own fontColor, else the
        # text's colour as it falls (currentColor, inherited). A Date input written `colorScheme: "dark"` with
        # neither is light, as its own picker mark was.
        def caret_svg_color_style(tint)
          value = tint || attributes['fontColor']
          if value
            " style={{ color: #{color_style_expr(value)} }}"
          elsif date_picker? && attributes['colorScheme'] == 'dark'
            " style={{ color: '#{CARET_DARK_SCHEME_TINT}' }}"
          else
            ''
          end
        end

        def caret_svg(indent)
          c = @caret_svg
          "#{indent_str(indent)}<svg aria-hidden=\"true\" focusable=\"false\" viewBox=\"0 0 24 24\" fill=\"none\" " \
            "stroke=\"currentColor\" strokeWidth={2} strokeLinecap=\"round\" strokeLinejoin=\"round\" " \
            "className=\"pointer-events-none absolute top-1/2 -translate-y-1/2 right-[#{c[:right]}px] " \
            "w-[#{c[:width]}px] h-[#{c[:height]}px]\"#{caret_svg_color_style(c[:tint])}>" \
            "<path d=\"#{CARET_CHEVRON_PATH}\" /></svg>"
        end

        # The control in its box, with the caret over it. Without a default caret (a list box, a raster src) the
        # control is emitted as it was.
        def wrap_in_caret_box(control_jsx, indent, box_classes, box_styles)
          return control_jsx if @caret_svg.nil?

          inner = control_jsx.lines.map { |l| l.strip.empty? ? l : "  #{l}" }.join
          classes = (['relative', 'inline-flex'] + box_classes).join(' ')
          "#{indent_str(indent)}<div className=\"#{classes}\"#{box_style_attr(box_styles)}>\n" \
            "#{inner}\n#{caret_svg(indent + 2)}\n#{indent_str(indent)}</div>"
        end

        # Parts are [:lit, text] / [:expr, js] so one renderer can decide
        # between a plain string and a template literal.
        def caret_glyph_layer(caret)
          if caret['src']
            url = "url(\"/images/#{resolve_image_extension(caret['src'].to_s)}\")"
            moded = ImageModes.name_with_modes(caret['src'].to_s)
            return [[:lit, moded ? "var(#{ImageModes.variable(moded)}, #{url})" : url]]
          end

          head = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="'
          tail = "\" stroke-width=\"2\" stroke-linecap=\"round\" stroke-linejoin=\"round\">" \
                 "<path d=\"#{CARET_CHEVRON_PATH}\"/></svg>"
          [[:lit, "url(\"data:image/svg+xml,#{svg_uri_encode(head)}"]] +
            caret_color_parts(caret['tintColor'] || caret_default_tint, uri: true, fallback: caret_default_tint) +
            [[:lit, "#{svg_uri_encode(tail)}\")"]]
        end

        # The glyph's tint when caretAttributes names none: light on a Date
        # input with a dark colorScheme (the only element colorScheme is
        # written on, build_date_style_attr), else the default.
        def caret_default_tint
          date_picker? && attributes['colorScheme'] == 'dark' ? CARET_DARK_SCHEME_TINT : CARET_DEFAULT_TINT
        end

        def caret_box_layer(color)
          parts = caret_color_parts(color, uri: false, fallback: 'transparent')
          [[:lit, 'linear-gradient(']] + parts + [[:lit, ', ']] + parts + [[:lit, ')']]
        end

        # A colors.json name resolves at runtime through
        # `ColorManager.resolveColor`, whose return type is `string | undefined`
        # — and the conformance host reverse-maps every `#FF0000` in a fixture
        # to its `dark_red` entry, so the generated caret fixture takes this
        # branch. Two things go wrong without the `??`:
        #   * `encodeURIComponent(undefined)` is a TS2345 on the typed
        #     parameter — CI's "generated code must have zero type errors"
        #     step caught it on run 35172403874 before any pixel was drawn;
        #   * inside the template literal an unresolved name renders the text
        #     `undefined` into the CSS, which invalidates the whole
        #     `background-image` and takes the glyph down with the box.
        # The fallbacks are the defaults the layer would have had anyway: the
        # glyph's default tint, and no paint for the box.
        def caret_color_parts(value, uri:, fallback:)
          # The glyph is an SVG data URI, which sees no custom property: its
          # colour is the hex (it follows the mode at the next render only).
          expr = color_style_expr(value, css_var: !uri)
          if expr.start_with?("'")
            literal = expr[1..-2]
            [[:lit, uri ? svg_uri_encode(literal) : literal]]
          else
            guarded = "#{expr} ?? '#{fallback}'"
            [[:expr, uri ? "encodeURIComponent(#{guarded})" : "(#{guarded})"]]
          end
        end

        # Only the characters a data: URI cannot carry raw inside url("…").
        def svg_uri_encode(text)
          text.gsub(/[<>#"% ]/) { |ch| format('%%%02X', ch.ord) }
        end

        def js_string_expr(parts)
          return "'#{parts.map(&:last).join}'" if parts.none? { |kind, _| kind == :expr }

          "`#{parts.map { |kind, text| kind == :expr ? "${#{text}}" : text }.join}`"
        end

        def caret_px(value, default)
          number =
            case value
            when Numeric then value.to_f
            when /\A\d+(\.\d+)?\z/ then value.to_f
            else return default
            end
          (number % 1).zero? ? number.to_i : number
        end

        # `size` — how many option rows are visible. Only meaningful on a list
        # box, which is why HTML ignores it on a closed single select unless it
        # is > 1 (and then turns the select INTO a list box).
        def build_size_attr
          size = attributes['size']
          return '' unless size.is_a?(Numeric) || (size.is_a?(String) && size.match?(/\A\d+\z/))

          " size={#{size.to_i}}"
        end

        def build_multiple_attr
          multiple_select? ? ' multiple' : ''
        end

        # Build className attribute for select, with dynamic hint color when no value is selected
        # Is the selected value a binding? The hint/normal class swap only
        # exists when there is a runtime condition to swap on, and
        # build_class_name has to know the same answer to decide whether the
        # hint colour needs a custom property.
        # The list's selection, declared two-way under three spellings:
        # `selectedItem` first (the other paths' precedence), then
        # `selectedValue`, then the legacy `value`. Only `selectedValue` was
        # read, so a bound selectedItem reached the page as nothing — no value,
        # no onChange (ticket selectbox-selected-item-binding-is-read-once).
        def selection_attr
          attributes['selectedItem'] || attributes['selectedValue']
        end

        def selected_value_bound?
          value_binding = selection_attr
          !!(value_binding && has_binding?(value_binding))
        end

        def build_select_class_attr(class_name)
          value_binding = selection_attr

          expressions = []
          if value_binding && has_binding?(value_binding)
            prop = extract_binding_property(value_binding)
            hint_class = @select_hint_class
            font_color = attributes['fontColor']
            normal_class = font_color ? "text-#{font_color}" : ''
            expressions << "${#{prop} ? '#{normal_class}' : '#{hint_class}'}"
          end
          if has_binding?(attributes['enabled'])
            expressions << "${!#{extract_binding_property(attributes['enabled'])} ? 'opacity-50 cursor-not-allowed' : ''}"
          end

          return "className=\"#{class_name}\"" if expressions.empty?

          "className={`#{class_name} #{expressions.join(' ')}`}"
        end

        # The closed control's own colour while the placeholder row is the
        # selected one. `:has(option:first-child:checked)` is the runtime
        # condition expressed in CSS — the placeholder row is always emitted
        # first, and `:checked` follows the user's selection — so the literal
        # face gets the same closed-state colour the bound face gets from its
        # class swap. The colour rides the same custom property either way:
        # a palette name resolves through ColorManager at runtime, which no
        # `text-<name>` class could do for a bound value.
        def closed_state_hint_class
          return @closed_state_hint_class if defined?(@closed_state_hint_class)

          @closed_state_hint_class =
            if @declared_hint_color && placeholder_row?
              dynamic_styles['--jui-hint-color'] = color_style_expr(@declared_hint_color)
              "[&:has(option:first-child:checked)]:text-[var(--jui-hint-color)]"
            end
        end

        # Is a placeholder row emitted at all? A list box has no closed state,
        # so it never gets one (and the class would style the wrong thing).
        def placeholder_row?
          hint = attributes['prompt'] || attributes['hint'] || attributes['placeholder']
          !!hint && !multiple_select?
        end

        # The placeholder <option>'s own colour. Emitted only when hintColor
        # (or its placeholderColor alias) was actually DECLARED — the
        # `gray-400` fallback must stay a class so every existing select keeps
        # the markup it had.
        def hint_option_style
          return '' unless @declared_hint_color

          style_attr_for({ 'color' => color_style_expr(@declared_hint_color) })
        end

        def resolve_hint_text(hint)
          return hint unless hint
          resolved = convert_text_binding(hint)
          if resolved != hint && resolved.include?('{')
            resolved
          else
            hint
          end
        end

        def generate_dynamic_select(indent, id_attr, class_name, style_attr, testid_attr, tag_attr, value_attr, on_change, disabled_attr, items)
          items_prop = extract_binding_property(items)
          hint = attributes['prompt'] || attributes['hint'] || attributes['placeholder']
          hint_text = resolve_hint_text(hint)
          # Placeholder row is selectable (no `disabled hidden`) so picking
          # it clears the value back to "" — the unselected state mirrors
          # iOS / Android SelectBox behavior.
          # A list box has no closed state to label, so a blank row there is just
          # a selectable item meaning "nothing".
          hint_option = hint && !multiple_select? ?
            "\n#{indent_str(indent + 2)}<option value=\"\"#{hint_option_style}>#{hint_text}</option>" : ''
          class_attr = build_select_class_attr(class_name)

          # Canonical items are a plain string array ([String] — matches
          # SwiftJsonUI SelectBoxView's `items: [String]`); {value,text}
          # object elements stay supported as the web-side extended form.
          # The widening cast keeps the runtime dual-shape branch compatible
          # with ANY declared element type — on string[] items a bare
          # typeof-narrowing would reduce the object branch to `never` and
          # every property access to TS2339.
          opt_cast =
            if typescript?
              ' as string | number | { value?: string | number; id?: string | number; text?: string; label?: string }'
            else
              ''
            end
          <<~JSX.chomp
            #{indent_str(indent)}<select#{id_attr} #{class_attr}#{build_multiple_attr}#{build_size_attr}#{value_attr}#{on_change}#{disabled_attr}#{style_attr}#{testid_attr}#{tag_attr}>#{hint_option}
            #{indent_str(indent + 2)}{#{items_prop}?.map((item) => {
            #{indent_str(indent + 4)}const opt = item#{opt_cast};
            #{indent_str(indent + 4)}return typeof opt === 'object' && opt !== null
            #{indent_str(indent + 6)}? <option key={String(opt.value ?? opt.id ?? '')} value={String(opt.value ?? opt.id ?? '')}>{opt.text || opt.label}</option>
            #{indent_str(indent + 6)}: <option key={String(opt)} value={String(opt)}>{String(opt)}</option>;
            #{indent_str(indent + 2)}})}
            #{indent_str(indent)}</select>
          JSX
        end

        def generate_static_select(indent, id_attr, class_name, style_attr, testid_attr, tag_attr, value_attr, on_change, disabled_attr, items)
          options_jsx = items.map do |item|
            if item.is_a?(Hash)
              value = item['value'] || item['id'] || item['text']
              label = item['text'] || item['label'] || value
              "#{indent_str(indent + 2)}<option#{jsx_attr_text('value', value)}>#{JsonUIShared::StringLiterals.jsx_text(label)}</option>"
            else
              "#{indent_str(indent + 2)}<option#{jsx_attr_text('value', item)}>#{JsonUIShared::StringLiterals.jsx_text(item)}</option>"
            end
          end.join("\n")

          hint = attributes['prompt'] || attributes['hint'] || attributes['placeholder']
          if hint && !multiple_select?
            hint_text = resolve_hint_text(hint)
            # Placeholder row is selectable (no `disabled hidden`) so picking
            # it clears the value back to "" — the unselected state mirrors
            # iOS / Android SelectBox behavior.
            options_jsx = "#{indent_str(indent + 2)}<option value=\"\"#{hint_option_style}>#{hint_text}</option>\n#{options_jsx}"
          end

          class_attr = build_select_class_attr(class_name)

          <<~JSX.chomp
            #{indent_str(indent)}<select#{id_attr} #{class_attr}#{build_multiple_attr}#{build_size_attr}#{value_attr}#{on_change}#{disabled_attr}#{style_attr}#{testid_attr}#{tag_attr}>
            #{options_jsx}
            #{indent_str(indent)}</select>
          JSX
        end

        def build_value_attr
          value = selection_attr

          if value && has_binding?(value)
            prop = extract_binding_property(value)
            # React requires an array for a multi-select; the ViewModel may
            # still be holding the single-value shape, so normalise rather than
            # trust it and have React warn at runtime.
            return " value={Array.isArray(#{prop}) ? #{prop} : (#{prop} == null || #{prop} === '' ? [] : [#{prop}])}" if
              multiple_select?

            " value={#{prop}}"
          elsif value
            multiple_select? ? " defaultValue={[#{JsonUIShared::StringLiterals.ts(value)}]}" : jsx_attr_text('defaultValue', value)
          elsif (index_binding = attributes['selectedIndex']) && has_binding?(index_binding)
            build_index_value_attr(index_binding)
          elsif attributes['selectedIndex'].is_a?(Numeric)
            # A literal selectedIndex seeds the initial selection (33
            # cross-effect: web ignored it while ios honored it).
            items = attributes['items']
            if items.is_a?(Array)
              item = items[attributes['selectedIndex'].to_i]
              literal = item.is_a?(Hash) ? (item['value'] || item['label']) : item
              literal ? jsx_attr_text('defaultValue', literal) : ''
            else
              ''
            end
          else
            ''
          end
        end

        # selectedIndex is a two-way binding, so the <select> must be a
        # controlled component: resolve the item at the bound index to the
        # same value string the <option> rows emit (dual-shape aware).
        def build_index_value_attr(index_binding)
          index_prop = extract_binding_property(index_binding)
          items = attributes['items']

          if items.is_a?(String) && has_binding?(items)
            items_prop = extract_binding_property(items)
            sel_cast =
              if typescript?
                ' as string | number | { value?: string | number; id?: string | number } | undefined'
              else
                ''
              end
            " value={(() => { const sel = #{items_prop}?.[#{index_prop} ?? -1]#{sel_cast}; return sel != null && typeof sel === 'object' ? String(sel.value ?? sel.id ?? '') : String(sel ?? ''); })()}"
          elsif items.is_a?(Array)
            values = items.map do |item|
              raw = item.is_a?(Hash) ? (item['value'] || item['id'] || item['text']) : item
              JsonUIShared::StringLiterals.ts_single(raw)
            end
            " value={[#{values.join(', ')}][#{index_prop} ?? -1] ?? ''}"
          else
            ''
          end
        end

        def build_on_change
          handler = attributes['onValueChange'] || attributes['onValueChanged']
          if handler
            if has_binding?(handler)
              return operation_attr('onChange', '(e)', declared_handler_call(handler, changed_value_expr, handler_index_expr))
            else
              return operation_attr('onChange', '(e)', "#{handler}?.(#{changed_value_expr})")
            end
          end

          # Auto-generate onChange from value binding (two-way binding)
          value_key = selection_attr
          index_key = attributes['selectedIndex'] unless value_key
          value_key ||= index_key
          if value_key && has_binding?(value_key)
            property_name = value_key.match(/@\{(.+)\}/)[1]
            handler_name = "on#{property_name[0].upcase}#{property_name[1..]}Change"
            # A selectedIndex binding is a NUMBER both ways: the value side
            # resolves the item at the index (build_index_value_attr), so the
            # write-back reports the index, not the option's string. The
            # placeholder row occupies DOM index 0 when present, and picking it
            # reports -1 — the same "nothing selected" the value side renders
            # for. (Reporting `e.target.value` typed the handler's argument as
            # a string, which the declared `(value: number) => void` rejects.)
            if index_key
              index_expr = placeholder_row? ? 'e.target.selectedIndex - 1' : 'e.target.selectedIndex'
              return operation_attr('onChange', '(e)', "data.#{handler_name}?.(#{index_expr})")
            end
            return operation_attr('onChange', '(e)', "data.#{handler_name}?.(#{changed_value_expr})")
          end

          # No own write-back: the selection still happens, and a declared
          # onClick is called from it.
          operation_attr('onChange', '(e)', nil)
        end

        # `e.target.value` on a multi-select is only the FIRST selected option,
        # which silently loses every other selection — the whole point of the
        # attribute. selectedOptions is the full set.
        # The call to a declared onValueChange, as the class the layout's data
        # declares it with says (attribute_definitions SelectBox.onValueChange,
        # "the same on every platform"), by its parameters — the table sjui's
        # pick_invocation and kjui's value_change_call switch on:
        # - `()` with nothing;
        # - a lone `(String)` with the item (the definition: "the selected item
        #   as a String, with selectedIndex bound too");
        # - a lone `(Int)` with the index;
        # - `(String, Int)` with the viewId (JsonUIShared::LayoutPath.view_id:
        #   the id, else `selectBox_<path>`) and the index;
        # - `(String, String)` with the viewId and the item.
        # The index is the picked row's place in the items (handler_index_expr)
        # whatever is bound, as on sjui / kjui (the bound selectedIndex, else
        # the item's place in `items`). A date box has none (index_expr nil):
        # an Int-taking declaration there is the build's warning
        # (BindingValidatorCore.date_pick_handler_problem) and is called with
        # the value, as before.
        #
        # Through 1.9.33 the parameters were not read: `(String, X)` took the
        # viewId and "the index where selectedIndex is bound, the item
        # otherwise", and every other shape the value. So a lone `(Int)` took
        # the item string (`e.target.value`), `(String, Int)` with selectedItem
        # bound took it too, and `(String, String)` with selectedIndex bound
        # took the index — TS2345 under strict each, and the wrong argument at
        # run time. Before 1.9.0 every one took the value alone (TS2554 for a
        # declared `()`). An undeclared handler (the build's binding warning
        # asks for its declaration) and any other shape keep that reading.
        def declared_handler_call(handler, value_expr, index_expr)
          callee = extract_binding_property(handler)
          classes = config['_data_classes'] || {}
          name = handler.is_a?(String) ? handler[/\A@\{\s*([^}]+?)\s*\}\z/, 1] : nil
          klass = self.class.declared_class(handler, classes)
          params = name ? self.class.declared_parameters(name, classes).map { |t| t.delete_suffix('?') } : []
          case params
          when ['String'] then return "#{callee}?.(#{value_expr})"
          when %w[String String] then return "#{callee}?.(#{view_id_expr}, #{value_expr})"
          when ['Int'] then return "#{callee}?.(#{index_expr})" if index_expr
          when %w[String Int] then return "#{callee}?.(#{view_id_expr}, #{index_expr})" if index_expr
          end

          if klass.match?(/\(\s*\)\s*->/)
            "#{callee}?.()"
          elsif klass.match?(VIEW_ID_CLASS)
            "#{callee}?.(#{view_id_expr}, #{selection_index_expr || value_expr})"
          else
            "#{callee}?.(#{value_expr})"
          end
        end

        # A declared class whose first parameter is the viewId: `(String, X)`.
        VIEW_ID_CLASS = /\(\s*\(?\s*String\s*,/.freeze

        def self.declared_class(handler, data_classes)
          name = handler.is_a?(String) && handler[/\A@\{\s*([^}]+?)\s*\}\z/, 1]
          name ? data_classes[name].to_s : ''
        end

        # Whether this node hands its handler a viewId: a SelectBox whose
        # onValueChange the data declares `(String, X)`. The one judgment
        # the call above and IncludePaths (which layouts take `jsonuiPath`)
        # both take.
        def self.hands_view_id?(node, data_classes)
          return false unless node.is_a?(Hash) && JsonUIShared::TypeSynonyms.drawn_type(node['type'].to_s) == 'SelectBox'

          handler = node['onValueChange'] || node['onValueChanged'] || node['onChange']
          declared_class(handler, data_classes).match?(VIEW_ID_CLASS)
        end

        # The picked row's place in the items, for a handler declared to take
        # an Int: the DOM's selectedIndex, one less with a placeholder row
        # (-1 for the placeholder itself, the "nothing selected" the value
        # side renders for). nil for a multi-select, which picks no one row.
        def handler_index_expr
          return nil if multiple_select?

          placeholder_row? ? 'e.target.selectedIndex - 1' : 'e.target.selectedIndex'
        end

        # The new index where selectedIndex is what is bound (no selected
        # item or value), for a handler declared to take it.
        def selection_index_expr
          index = attributes['selectedIndex']
          return nil if selection_attr || !(index.is_a?(String) && has_binding?(index))

          placeholder_row? ? 'e.target.selectedIndex - 1' : 'e.target.selectedIndex'
        end

        def changed_value_expr
          multiple_select? ? 'Array.from(e.target.selectedOptions).map((o) => o.value)' : 'e.target.value'
        end

        def build_disabled_attr
          enabled = attributes['enabled']
          return '' if enabled.nil?

          if has_binding?(enabled)
            " disabled={!#{extract_binding_property(enabled)}}"
          elsif enabled == false
            ' disabled'
          else
            ''
          end
        end

        def generate_date_picker(indent)
          class_name = build_class_name
          box_classes = []
          box_styles = {}
          if @caret_svg
            box_classes, control_classes = split_layout_classes(class_name)
            class_name = (control_classes + ['w-full']).join(' ')
            box_styles = take_box_styles!
          end
          style_attr = build_style_attr
          id_attr = build_id_attr
          testid_attr = build_testid_attr + build_aria_label_attr
          tag_attr = build_tag_attr
          disabled_attr = build_disabled_attr

          # Determine input type from datePickerMode
          date_picker_mode = JsonUIShared::EnumSpelling.lowered(attributes['datePickerMode'], 'SelectBox', 'datePickerMode')
          input_type = case date_picker_mode
                       when 'time' then 'time'
                       when 'datetime', 'dateandtime' then 'datetime-local'
                       else 'date'
                       end

          # A Date SelectBox's value is its selectedDate alone (the orchestrator's ruling,
          # jsonui-cli 1.9.0; SSoT common.bind primaryValue, by
          # selectItemType). selectedValue and the undeclared `value` were
          # read after it here and not by sjui; the shared validator names a
          # Date box's selectedValue / selectedItem / selectedIndex.
          date_value = attributes['selectedDate']
          # The value is the mode's fixed pattern (date yyyy-MM-dd, time HH:mm,
          # dateAndTime "yyyy-MM-dd HH:mm"), apart from dateStringFormat; the
          # input speaks ISO (yyyy-MM-dd / HH:mm / yyyy-MM-ddTHH:mm). Every
          # value the input takes goes through toIsoDateValue (the fixed
          # pattern first, then dateStringFormat) and every value it reports
          # through formatDateValue (emit_date_format_helper). dateStringFormat
          # used to shape the value as well (ticket
          # 2026-12-13-sjui-selectbox-time-value-is-display-text).
          value_attr = if date_value && has_binding?(date_value)
                         prop = extract_binding_property(date_value)
                         " value={#{date_to_input(prop, input_type)}}"
                       elsif date_value
                         # A static date is where the input starts, and the
                         # user changes it (ticket static-valued-controls-do-not-
                         # change-on-a-users-tap): `value` with no onChange held
                         # it still.
                         " defaultValue={#{date_to_input(JsonUIShared::StringLiterals.ts_single(date_value.to_s), input_type)}}"
                       else
                         ''
                       end

          # Min/max date. Both are declared binding-capable, and the quoted
          # interpolation handed the <input> the literal characters `@{v}` —
          # not a date, so the browser drops the bound and the field accepts
          # anything. A binding becomes a JSX expression. Read as the value is.
          # A time field's bounds are that time on the day being picked, and a
          # min later than its max applies none (timeBoundValue leaves both
          # attributes out: the browser would take it as a range over midnight).
          if time_bounded?(input_type)
            min_attr = time_bound_attr('min')
            max_attr = time_bound_attr('max')
          else
            min_attr = date_bound_attr('min', attributes['minimumDate'], input_type)
            max_attr = date_bound_attr('max', attributes['maximumDate'], input_type)
          end

          # minuteInterval / datePickerStyle / click-to-open
          step_attr = build_minute_interval_attr(input_type)
          picker_attr = build_date_picker_style_attr
          click_attr = build_date_picker_click_attr

          # onChange handler
          on_change = build_date_on_change(date_value, input_type)

          # Apply color-scheme for dark backgrounds so the calendar icon is visible
          date_style = build_date_style_attr
          combined_style = date_style.empty? ? style_attr : date_style

          jsx = "#{indent_str(indent)}<input#{id_attr} className=\"#{class_name}\" type=\"#{input_type}\"#{value_attr}#{on_change}#{min_attr}#{max_attr}#{step_attr}#{picker_attr}#{click_attr}#{disabled_attr}#{combined_style}#{testid_attr}#{tag_attr} />"

          wrap_with_visibility(wrap_in_caret_box(jsx, indent, box_classes, box_styles), indent)
        end

        def build_date_style_attr
          color_scheme = attributes['colorScheme']
          existing_style = build_style_attr

          if color_scheme
            if existing_style.include?('style=')
              existing_style.sub('style={{', "style={{ colorScheme: '#{color_scheme}',")
            else
              " style={{ colorScheme: '#{color_scheme}' }}"
            end
          else
            existing_style
          end
        end

        def build_date_on_change(date_value, input_type = 'date')
          @uses_date_format = true
          value_expr = "formatDateValue(e.target.value, '#{input_type}')"
          # The browser only marks a typed time outside min / max :invalid; the
          # value reported is moved to the nearer end, as on iOS and Android.
          value_expr = "clampTimeValue(#{value_expr}, #{time_bound_args})" if time_bounded?(input_type)

          # Custom handler takes priority
          handler = attributes['onValueChange']
          if handler && has_binding?(handler)
            return operation_attr('onChange', '(e)', declared_handler_call(handler, value_expr, nil))
          end

          # Auto-generate from selectedDate binding
          if date_value && has_binding?(date_value)
            property_name = date_value.match(/@\{(.+)\}/)[1]
            handler_name = "on#{property_name[0].upcase}#{property_name[1..]}Change"
            return operation_attr('onChange', '(e)', "data.#{handler_name}?.(#{value_expr})")
          end

          # The picked date is the selection a declared onClick follows.
          operation_attr('onChange', '(e)', nil)
        end

        def date_string_format
          format = attributes['dateStringFormat']
          format.is_a?(String) && !format.empty? ? format : nil
        end

        # `min` / `max` on the date input, in the input's ISO: a static value is
        # its literal, a bound one the expression it stands for, either read as
        # the value is.
        def date_bound_attr(name, value, input_type)
          return '' unless value

          expr = bound_value_expr(value) || JsonUIShared::StringLiterals.ts_single(value.to_s)
          " #{name}={#{date_to_input(expr, input_type)}}"
        end

        # A time input with a minimumDate or maximumDate.
        def time_bounded?(input_type)
          input_type == 'time' && (attributes['minimumDate'] || attributes['maximumDate'])
        end

        # The bounds as JS expressions (undefined for a side not given), then
        # dateStringFormat when the layout names one.
        def time_bound_args
          args = %w[minimumDate maximumDate].map do |key|
            value = attributes[key]
            next 'undefined' unless value

            bound_value_expr(value) || JsonUIShared::StringLiterals.ts_single(value.to_s)
          end
          format = date_string_format
          args << JsonUIShared::StringLiterals.ts_single(format) if format
          args.join(', ')
        end

        def time_bound_attr(name)
          @uses_date_format = true
          " #{name}={timeBoundValue('#{name}', #{time_bound_args})}"
        end

        # A value (a JS expression) as the ISO the input takes: the fixed
        # pattern first, then dateStringFormat when the layout names one.
        def date_to_input(expr, input_type)
          @uses_date_format = true
          args = [expr, "'#{input_type}'"]
          format = date_string_format
          args << JsonUIShared::StringLiterals.ts_single(format) if format
          "toIsoDateValue(#{args.join(', ')})"
        end

        # minuteInterval — `step` is in seconds, so the interval is minutes * 60.
        # Only a time-bearing input has minutes to step through.
        def build_minute_interval_attr(input_type)
          interval = attributes['minuteInterval']
          return '' unless interval.is_a?(Numeric) && interval.positive?
          return '' unless %w[time datetime-local].include?(input_type)

          " step={#{interval.to_i * 60}}"
        end

        # datePickerStyle — the wheel/compact/graphical chrome is UIKit's, and a
        # native web date input has none of it. What the web CAN honour is
        # whether the picker is presented or merely available: `graphical` and
        # `inline` mean "show the picker", so the calendar is opened as soon as
        # the field takes focus (HTMLInputElement.showPicker). The wheel styles
        # have no web analogue and fall through to the native control.
        def build_date_picker_style_attr
          style = JsonUIShared::EnumSpelling.lowered(attributes['datePickerStyle'], 'SelectBox', 'datePickerStyle').to_s
          return '' unless %w[graphical inline].include?(style)

          ' onFocus={(e) => e.currentTarget.showPicker?.()}'
        end

        # A native date input opens its calendar only from the indicator icon
        # at its right edge; a click anywhere else in the box merely focuses
        # the field, and a person tapping the visible control expects the
        # calendar (reported on a web admin face, 2026-09-14). Every click
        # therefore asks for the picker, whatever the datePickerStyle. Guarded
        # because showPicker throws where it cannot open (no user activation,
        # a cross-origin frame) — the native control is the fallback either
        # way, and an engine without showPicker simply keeps its own behaviour.
        # Independent of the focus hook above: focus is the "present it"
        # semantics of graphical/inline; click is what a pointer does.
        def build_date_picker_click_attr
          ' onClick={(e) => { try { e.currentTarget.showPicker?.(); } catch {} }}'
        end
      end
    end
  end
end
