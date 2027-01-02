# frozen_string_literal: true

require_relative 'base_converter'

module RjuiTools
  module React
    module Converters
      class TextFieldConverter < BaseConverter
        def convert(indent = 2)
          apply_defaults
          class_name = build_class_name
          style_attr = build_style_attr
          id_attr = build_id_attr
          testid_attr = build_testid_attr + build_aria_label_attr
          tag_attr = build_tag_attr

          attrs = build_attributes
          on_change = build_on_change
          disabled_attr = build_disabled_attr

          focus_attrs = build_focus_binding_attrs
          submit_attr = build_on_submit_attr

          jsx = "#{indent_str(indent)}<input#{id_attr} className=\"#{class_name}\"#{style_attr}#{attrs}#{on_change}#{focus_attrs}#{submit_attr}#{disabled_attr}#{testid_attr}#{tag_attr} />"

          wrap_with_visibility(jsx, indent)
        end

        protected

        # rjui.config's defaults.textField: fontColor, padding and background, for a TextField that
        # does not write them (the layout's own keys win). They were written into the typed
        # attributes before those were built, and any of them failed the build (NoMethodError on
        # nil). No cornerRadius: a TextField with none is square on every platform (the requester's
        # ruling 2026-11-15, ticket jui-button-default-corner-radius-differs).
        def apply_defaults
          given = defaults('textField').slice('fontColor', 'padding', 'background').compact
          return if given.empty?

          @json = given.merge(json)
          @attributes = nil
        end

        # A text input keeps a CSS border: its text stays clear of its own
        # frame, and its focus ring is the outline (BaseConverter#
        # border_draws_over_content?).
        def border_draws_over_content?
          false
        end

        def build_class_name
          classes = [super]

          # Default input styles (no border unless explicitly set via borderWidth)
          classes << 'outline-none'
          classes << 'focus:ring-2 focus:ring-blue-500'

          # Border style (only when borderWidth is set)
          if attributes['borderWidth'] || attributes['borderStyle']
            case JsonUIShared::EnumSpelling.lowered(attributes['borderStyle'], 'TextField', 'borderStyle')
            when 'roundedrect'
              classes << 'rounded-md'
            when 'line'
              classes << 'border-b border-t-0 border-l-0 border-r-0 rounded-none'
            when 'none'
              classes << 'border-0'
            end
          end

          # Placeholder color. Through map_color, like every other colour:
          # interpolating the raw value emits `placeholder-#FF0000`, which is
          # not a Tailwind class at all (rjui-offpalette-hex-dead-tailwind-class
          # — the policy existed, this caller predated it). The conformance
          # host hid it: its generated shim defines `.placeholder-dark_red`,
          # so the palette-named spelling rendered while the hex died.
          #
          # A BOUND colour cannot go through map_color either — it decides the
          # value is a palette name (it does not start with `#`) and builds
          # `placeholder-@{v}`. `::placeholder` is a pseudo-element, so an
          # inline declaration cannot reach it; the binding rides a custom
          # property that the arbitrary value reads back.
          if attributes['hintColor'] || attributes['placeholderColor']
            color = attributes['hintColor'] || attributes['placeholderColor']
            classes << (bound_state_color_class(color, custom_property: '--jui-hint-color', prefix: 'placeholder') ||
                        TailwindMapper.map_color(color, 'placeholder'))
          end

          # Placeholder FONT. `::placeholder` is a pseudo-element, so it is
          # unreachable from the inline style the rest of the font handling
          # uses — Tailwind's `placeholder:` variant with an arbitrary value is
          # the only surface that can carry it.
          if (hint_font = attributes['hintFont']) && has_binding?(hint_font) && (font = bound_value_expr(hint_font))
            # A bound font reaches the pseudo-element through a custom property.
            dynamic_styles['--jui-hint-font'] = font
            classes << 'placeholder:[font-family:var(--jui-hint-font)]'
          elsif hint_font
            classes << "placeholder:[font-family:#{hint_font.to_s.gsub(/\s+/, '_')}]"
          end
          if (hint_font_size = attributes['hintFontSize'])
            classes << "placeholder:[font-size:#{TailwindMapper.font_size_css(hint_font_size, **font_scale_opts)}]"
          end
          # Declared for TextField as well as TextView, and only TextView read
          # it — the same pseudo-element reasoning applies, so it takes the
          # same variant class TextViewConverter emits.
          if (hint_leading = attributes['hintLineHeightMultiple'])
            classes << "placeholder:leading-[#{hint_leading}]"
          end

          # Disabled state
          if attributes['enabled'] == false || attributes['enabled'].is_a?(String)
            if attributes['disabledBackground']
              # A bound colour through a custom property, as Button's: in a class name it is no colour.
              classes << (bound_state_color_class(attributes['disabledBackground'], custom_property: '--jui-disabled-bg', prefix: 'disabled:bg') ||
                          TailwindMapper.map_color(attributes['disabledBackground'], 'disabled:bg'))
            else
              classes << 'disabled:bg-gray-100'
            end
            classes << 'disabled:cursor-not-allowed'
          end

          finalize_classes(classes)
        end

        def build_style_attr
          super

          # Corner radius
          if attributes['cornerRadius']
            px_style('borderRadius', attributes['cornerRadius'])
          end

          # Hint/placeholder color is now handled via Tailwind class in build_class_name

          # Caret (cursor) color: tintColor — the accent of the operable parts,
          # the cursor among them (1.9.0), as sjui (.tint) and kjui
          # (cursorColor) read it — else caretAttributes.fontColor.
          caret = attributes['tintColor'] || (attributes['caretAttributes'] && attributes['caretAttributes']['fontColor'])
          @dynamic_styles['caretColor'] = color_style_expr(caret) if caret

          # Text padding left
          if attributes['textPaddingLeft']
            @dynamic_styles['paddingLeft'] = "'#{TailwindMapper.rem(attributes['textPaddingLeft'])}'"
          end

          # Shadow
          # The one shadow value every web path writes (shadow_css_expr): its
          # opacity and a colors.json key were dropped here before. The pipe
          # form is the class (or the style) the common path wrote; this style
          # overrode it with a fixed shadow, so it never drew on a TextField.
          shadow = attributes['shadow']
          if shadow.is_a?(Hash)
            @dynamic_styles['boxShadow'] = shadow_css_expr(shadow)
          elsif shadow && !(shadow.is_a?(String) && shadow.include?('|'))
            @dynamic_styles['boxShadow'] = "'0 2px 4px rgba(0,0,0,0.1)'"
          end

          # One renderer for every converter (BaseConverter#style_attr_for):
          # the SPREAD sentinel and the `React.CSSProperties` assertion a
          # custom-property key needs are handled in ONE place. Six converters
          # had hand-copied this loop, and four of the copies had lost the
          # assertion — which only surfaced when a bound colour started
          # writing `--jui-*` keys and the host's tsc rejected them.
          style_attr_for(@dynamic_styles)
        end

        def build_attributes
          attrs = []

          # Type based on input attribute
          input_type = determine_input_type
          # A bound input picks the element type at run time, from the same
          # table the literal path reads; a value it does not know is text.
          input_expr = bound_value_expr(attributes['input'])
          type_value = if input_expr
                         lookup = js_object_literal(declared_lookup('input') { |s| input_type_for(s) })
                         "((#{lookup})[String(#{input_expr})] ?? 'text')"
                       end
          # A bound secure follows the data: as written, a binding is truthy.
          secure_expr = bound_value_expr(attributes['secure'])
          attrs << if secure_expr
                     " type={(#{secure_expr}) ? 'password' : #{type_value || "'#{input_type}'"}}"
                   elsif type_value
                     " type={#{type_value}}"
                   else
                     " type=\"#{input_type}\""
                   end

          # Name attribute
          attrs << jsx_attr_text('name', attributes['name']) if attributes['name']

          # Placeholder (hint in SwiftJsonUI terminology)
          placeholder = attributes['hint'] || attributes['placeholder']
          if placeholder
            resolved = convert_binding(placeholder)
            if has_binding?(placeholder)
              # One expression (attribute_expression): the JSX child form
              # below loses the text around a binding.
              attrs << " placeholder={#{attribute_expression(placeholder)}}"
            elsif resolved != placeholder && resolved.include?('{')
              attrs << " placeholder={#{resolved.gsub(/^\{|\}$/, '')}}"
            elsif (string_resolved = resolve_display_text(placeholder))
              # The strings.json key, else the text a key holds ->
              # StringManager (resolve_display_text), as sjui's hint
              # (get_text_with_string_manager) and kjui's resolve. Until
              # jsonui-cli 1.9.8 this was the key only: the comment named
              # get_text_with_string_manager, which nothing here called.
              # Text no entry holds falls through unchanged.
              attrs << " placeholder=#{string_resolved}"
            else
              attrs << jsx_attr_text('placeholder', placeholder)
            end
          end

          # Value handling depends on binding presence. `bind` is the
          # alternative spelling iOS already accepts here
          # (textfield_converter.rb: text || value || bind).
          text_value = attributes['text']
          if text_value
            if has_binding?(text_value)
              # Binding present: use controlled component (value + onChange)
              attrs << " value={#{attribute_expression(text_value)}}"
            else
              # No binding: use uncontrolled component (defaultValue only)
              attrs << jsx_attr_text('defaultValue', text_value)
            end
          end

          # Max length
          (max_length = max_length_attr(attributes['maxLength'])) && attrs << max_length

          # Auto complete / content type. A bound value matches no key, so the
          # attribute was dropped entirely — the same mapping happens at
          # runtime instead. An unmapped value yields undefined, which React
          # omits, exactly like the static path's `if autocomplete`.
          content_type = attributes['contentType']
          if (content_type_expr = bound_value_expr(content_type))
            lookup = js_object_literal(declared_table(CONTENT_TYPE_AUTOCOMPLETE, 'contentType'))
            attrs << " autoComplete={(#{lookup})[String(#{content_type_expr})]}"
          elsif content_type
            autocomplete = map_content_type(content_type)
            attrs << " autoComplete=\"#{autocomplete}\"" if autocomplete
          end

          # Input mode (for mobile keyboards)
          if (bound = bound_enum_attr('inputMode', attributes['input'], 'input') { |s| map_input_mode(s) })
            attrs << bound
          elsif attributes['input']
            inputmode = map_input_mode(attributes['input'])
            attrs << " inputMode=\"#{inputmode}\"" if inputmode
          end

          # Return key type (for form submission)
          if (bound = bound_enum_attr('enterKeyHint', attributes['returnKeyType'], 'returnKeyType') { |s| map_return_key(s) })
            attrs << bound
          elsif attributes['returnKeyType']
            enter_key_hint = map_return_key(attributes['returnKeyType'])
            attrs << " enterKeyHint=\"#{enter_key_hint}\"" if enter_key_hint
          end

          # Auto focus
          attrs << ' autoFocus' if attributes['autoFocus']

          # Read only
          (read_only = read_only_attr(attributes['editable'])) && attrs << read_only

          # Native browser validation. Both are declared `platform: react`, i.e.
          # they exist FOR the web, so there is no other surface to defer to.
          if attributes['pattern']
            attrs << jsx_attr_text('pattern', attributes['pattern'])
          end
          attrs << ' required' if attributes['required'] == true || attributes['required'] == 'true'

          # Soft-keyboard behaviour. The declared values are the UIKit spellings;
          # HTML has its own vocabulary for the same two ideas.
          if (bound = bound_enum_attr('autoCapitalize', attributes['autocapitalizationType'],
                                      'autocapitalizationType') { |s| map_autocapitalization(s) })
            attrs << bound
          elsif attributes['autocapitalizationType']
            capitalize = map_autocapitalization(attributes['autocapitalizationType'])
            attrs << " autoCapitalize=\"#{capitalize}\"" if capitalize
          end
          if (correct_expr = bound_value_expr(attributes['autocorrectionType']))
            lookup = js_object_literal(declared_lookup('autocorrectionType') { |s| map_autocorrection(s) })
            correct = "(#{lookup})[String(#{correct_expr})]"
            # `default` (unmapped) leaves both to the browser, as the literal does.
            attrs << " autoCorrect={#{correct}} spellCheck={((c) => (c === undefined ? undefined : c === 'on'))(#{correct})}"
          elsif attributes['autocorrectionType']
            correct = map_autocorrection(attributes['autocorrectionType'])
            # spellCheck rides along: `no` means "stop correcting me", and a
            # browser that only honours one of the two should still obey.
            attrs << " autoCorrect=\"#{correct}\" spellCheck={#{correct == 'on'}}" if correct
          end

          attrs.join
        end

        # UITextAutocapitalizationType spellings -> the HTML autocapitalize values.
        def map_autocapitalization(value)
          case JsonUIShared::EnumSpelling.lowered(value, 'TextField', 'autocapitalizationType')
          when 'none' then 'off'
          when 'words' then 'words'
          when 'sentences' then 'sentences'
          when 'allcharacters', 'characters' then 'characters'
          end
        end

        # UITextAutocorrectionType spellings -> the HTML autocorrect values.
        # `default` is deliberately unmapped: it means "leave it to the platform",
        # and emitting an explicit value would override the browser default.
        def map_autocorrection(value)
          case JsonUIShared::EnumSpelling.lowered(value, 'TextField', 'autocorrectionType')
          when 'no', 'off', 'false' then 'off'
          when 'yes', 'on', 'true' then 'on'
          end
        end

        def determine_input_type
          # Secure field takes precedence
          return 'password' if attributes['secure'] && !has_binding?(attributes['secure'])

          input_type_for(attributes['input'])
        end

        # The element type one `input` value asks for.
        def input_type_for(input)
          case JsonUIShared::EnumSpelling.lowered(input, 'TextField', 'input')
          when 'password'
            'password'
          when 'email'
            'email'
          # `signedDecimal` is a SIGNED decimal keyboard. HTML has no such
          # type: `number` already accepts a leading minus, and there is no
          # narrower input that means "decimal, sign allowed". So it lands on
          # exactly what `decimal` lands on, here and in map_input_mode, and
          # the two values are INDISTINGUISHABLE in the DOM. That is the
          # declared degradation (attribute_definitions `input`), not a gap
          # to close later -- a fixture that expects them to differ on web is
          # asserting something the platform cannot express.
          when 'number', 'decimal', 'signeddecimal', 'numberpad', 'decimalpad'
            'number'
          # date / time / datetime change the ELEMENT TYPE rather than the
          # keyboard hint, because they are not inputmode values -- inputmode
          # has no date-like token at all. This is the path SelectBox's
          # datepicker already takes, and the spellings match it.
          when 'date'
            'date'
          when 'time'
            'time'
          when 'datetime'
            'datetime-local'
          # `phone` is the declared enum spelling (see map_input_mode).
          when 'tel', 'phone', 'phonenumber', 'namephonepad'
            'tel'
          when 'url'
            'url'
          when 'search', 'websearch'
            'search'
          else
            'text'
          end
        end

        # contentType → the HTML `autocomplete` token, keyed by the lowercased
        # spelling. A table rather than a `case` so the bound path can emit
        # the SAME mapping as a runtime lookup instead of a second copy of it
        # (a duplicated vocabulary drifts).
        CONTENT_TYPE_AUTOCOMPLETE = {
          'username' => 'username',
          # A username field that also offers passkeys (WebAuthn conditional
          # mediation): `webauthn` after `username`, the order Chrome reads.
          'usernamewebauthn' => 'username webauthn',
          'password' => 'current-password',
          'newpassword' => 'new-password',
          'email' => 'email',
          'name' => 'name',
          'givenname' => 'given-name',
          'familyname' => 'family-name',
          'tel' => 'tel',
          'telephonenumber' => 'tel',
          'streetaddress' => 'street-address',
          'postalcode' => 'postal-code',
          'country' => 'country',
          'creditcardnumber' => 'cc-number'
        }.freeze

        def map_content_type(type)
          # An alias (`emailAddress`, `phone`) by its canonical spelling: a
          # Style reaches here as written, without `jui build`'s normalizer.
          canonical = JsonUIShared::EnumSpelling.canonical(type, 'TextField', 'contentType')
          CONTENT_TYPE_AUTOCOMPLETE[JsonUIShared::EnumSpelling.lowered(canonical, 'TextField', 'contentType')]
        end



        # Both spellings of each event fire, in declaration order — the web pair
        # (onFocus/onBlur) and the UIKit pair (onBeginEditing/onEndEditing) name
        # the same moment, and a layout may carry either.
        #
        # Written out per attribute rather than looped over a name list: the
        # attribute-coverage scan matches a literal `attributes['name']`, so a
        # loop reads as "nobody consumes this" and the attribute stays recorded
        # as a gap after it has been implemented.
        def declared_focus_calls
          [
            handler_call(attributes['onFocus']),
            handler_call(attributes['onBeginEditing'])
          ].compact
        end

        def declared_blur_calls
          [
            handler_call(attributes['onBlur']),
            handler_call(attributes['onEndEditing'])
          ].compact
        end

        # onSubmit fires on the return/done key. HTML `onSubmit` is a form event,
        # not an input one, so the key press is what has to be listened for.
        # Enter closes the field: it runs the focus chain first, then the
        # author's own handler — the same order sjui's combined .onSubmit block
        # uses. Merged into ONE onKeyDown because these are React props: a second
        # onKeyDown replaces the first rather than adding a listener, so emitting
        # them separately would silently drop whichever came first.
        def build_on_submit_attr
          calls = [next_focus_call, handler_call(attributes['onSubmit'])].compact
          return '' if calls.empty?

          body = calls.map { |c| "#{c};" }.join(' ')
          " onKeyDown={(e) => { if (e.key === 'Enter') { #{body} } }}"
        end

        # nextFocus — the id of the field to focus on submit. The target's ref is
        # the one ReactGenerator already hoists for every editable field with a
        # literal id (extract_focus_fields), so the chain needs nothing new; a
        # binding-form or missing id has no ref to reach for.
        def next_focus_call
          target = attributes['nextFocus']
          return nil unless target.is_a?(String) && !target.empty? && !has_binding?(target)

          "#{snake_to_camel_id(target)}Ref.current?.focus()"
        end

        def build_on_change
          # If custom handler is defined, use it (passing the event object)
          handler = attributes['onTextChange']
          if handler
            if has_binding?(handler)
              prop = extract_binding_property(handler)
              return " onChange={(e) => #{prop}?.(e.target.value)}"
            elsif string_event_handler?(handler)
              # onTextChange is declared "string": a bare name is the data's
              # closure, as '@{name}' is. It was written without `data.`, a
              # name nothing declares (bare-event-handler-is-dropped-without-
              # a-warning, the onTextChange half).
              return " onChange={(e) => #{add_viewmodel_data_prefix(string_event_name(handler))}?.(e.target.value)}"
            else
              return " onChange={(e) => #{handler}?.(e.target.value)}"
            end
          end

          # Auto-generate onChange from text binding property
          # e.g., text: "@{email}" -> onChange={(e) => data.onEmailChange?.(e.target.value)}
          if attributes['text'] && has_binding?(attributes['text'])
            # Use raw property name without data. prefix
            property_name = extract_raw_binding_property(attributes['text'])
            # Convert property name to onChange handler name (e.g., email -> onEmailChange)
            handler_name = "on#{capitalize_first(property_name)}Change"
            return " onChange={(e) => data.#{handler_name}?.(e.target.value)}"
          end

          ''
        end

        def capitalize_first(str)
          return str if str.nil? || str.empty?
          str[0].upcase + str[1..]
        end

        def build_disabled_attr
          enabled = attributes['enabled']
          return '' if enabled.nil?

          if enabled.is_a?(String) && enabled.start_with?('@{') && enabled.end_with?('}')
            " disabled={!#{extract_binding_property(enabled)}}"
          elsif enabled == false
            ' disabled'
          else
            ''
          end
        end
      end
    end
  end
end
