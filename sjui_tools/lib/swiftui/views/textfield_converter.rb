#!/usr/bin/env ruby

require_relative 'base_view_converter'
require_relative 'text_style_helper'
require_relative 'user_edit_binding_helper'
require_relative '../helpers/font_helper'
require_relative '../helpers/string_manager_helper'

module SjuiTools
  module SwiftUI
    module Views
      class TextFieldConverter < BaseViewConverter
        include SjuiTools::SwiftUI::Helpers::FontHelper
        include SjuiTools::SwiftUI::Helpers::StringManagerHelper
        include SjuiTools::SwiftUI::Views::TextStyleHelper
        include SjuiTools::SwiftUI::Views::UserEditBindingHelper
        def identifier_placed_inside?
          true
        end

        def convert
          # Get text field handler for this component
          textfield_handler = @binding_handler.is_a?(SjuiTools::SwiftUI::Binding::TextFieldBindingHandler) ?
                             @binding_handler :
                             SjuiTools::SwiftUI::Binding::TextFieldBindingHandler.new

          # hint (SwiftJsonUIではplaceholderではなくhint)
          hint_raw = @component['hint'] || @component['placeholder'] || ""
          if hint_raw.is_a?(String) && hint_raw.start_with?('@{') && hint_raw.end_with?('}')
            # Binding expression -> resolve to data property (canonical
            # expression parsing: path + optional '?? default')
            hint = SwiftUI::Binding::BindingExpression.swift_value_expr(hint_raw[2..-2])
          else
            # Use localized strings for snake_case hint text
            hint = get_text_with_string_manager("\"#{hint_raw}\"")
          end
          # `hintAttributes` carries the same placeholder spellings in a nested
          # object. Merged onto the component so one code path below reads both
          # forms, and **the nested keys win**: a bag scoped to the hint is a
          # more specific statement than the flat spelling, which is the
          # ordinary cascade rule and the one every other reader takes
          # (rjui `label_converter`, kjui `text_component`, this tool's own
          # Label and SelectBox converters). `||=` had it backwards — the flat
          # spelling won whenever it was present, and the comment right above
          # it said the opposite.
          if @component['hintAttributes'].is_a?(Hash)
            attrs = @component['hintAttributes']
            @component = @component.dup
            @component['hintColor'] = attrs['fontColor'] || attrs['color'] || @component['hintColor']
            @component['hintFont'] = attrs['font'] || @component['hintFont']
            @component['hintFontSize'] = attrs['fontSize'] || @component['hintFontSize']
            @component['hintLineHeightMultiple'] =
              attrs['lineHeightMultiple'] || @component['hintLineHeightMultiple']
          end

          # The styled overlay draws the placeholder itself, so the native
          # field gets an empty one — otherwise the two would both draw.
          hint_literal = hint
          hint = '""' if styled_placeholder?
          id = @component['id'] || "textField"

          # Get text binding
          text_binding = if @component['text'] && is_binding?(@component['text'])
                          textfield_handler.get_text_binding(@component)
                        else
                          # A literal `text` seeds the field's initial content
                          # (the UIKit runtime sets field.text and the dynamic
                          # path renders it); no `text` opens it empty. Either
                          # way a local @State keeps the field editable,
                          # matching UIKit and Dynamic. No `text` used to get
                          # `.constant("")`: the user could not type into it,
                          # and onTextChange — wired to a `$` binding only —
                          # was dropped with no warning (ticket sjui-textfield-
                          # without-a-text-binding-cannot-be-typed-into-and-
                          # drops-ontextchange).
                          # No id: its position (position_name), not camelCased.
                          initial = @component['text'].is_a?(String) ? @component['text'] : ''
                          state_name = @component['id'] ? "#{to_camel_case(@component['id'])}Text" : "#{position_name('textField')}Text"
                          @state_variables << "@State private var #{state_name}: String = #{swift_string_literal(initial)}"
                          "$#{state_name}"
                        end

          # onTextChange: called from the binding the field writes through,
          # so the user's edits fire it and the view model's own writes /
          # a test's initialState do not (UserEditBindingHelper). The field
          # and the clear button get this binding — tapping clear is the
          # user's edit. The styled placeholder only reads the text, so it
          # keeps the plain one.
          display_binding = text_binding
          if handler_reference?(@component['onTextChange']) && text_binding.start_with?('$')
            handler_call = get_event_handler_invocation(@component['onTextChange'], view_id, 'newValue')
            # The handler is handed the edit cut to maxLength where
            # apply_max_length enforces it (a literal maxLength over a data
            # binding), so it sees what the field keeps.
            narrow = @component['maxLength'] if text_binding.start_with?('$data.')
            generation = user_edit_generation
            text_binding = user_edit_binding(text_binding, handler_call, generation: generation, max_length: narrow)
          end

          # Check if it should be a SecureField
          is_secure = textfield_handler.is_secure_field?(@component)

          # hideOnFocused: EXPLICIT true hides the placeholder the moment the
          # field focuses (UIKit SJUITextField semantics), driven by the
          # auto-generated <id>IsFocused property. Absent keeps the historical
          # SwiftUI behaviour (placeholder until text is typed) so existing
          # screens do not change under them; explicit false is the same.
          if @component['hideOnFocused'] == true && @component['id'] && hint != '""'
            focus_prop = "#{to_camel_case(@component['id'])}IsFocused"
            hint = "data.#{focus_prop} ? \"\" : #{hint}"
          end

          # TextField or SecureField.
          #
          # `secure` is declared boolean|binding, and a binding cannot pick
          # the view at generation time — `is_secure_field?` compares against
          # `true` and a `@{...}` is neither, so a bound declaration always
          # rendered the plain field and the password was on screen. The two
          # views are picked at run time instead. `Group` is what makes the
          # branch a single view, so every modifier the rest of this converter
          # appends still applies to both arms unchanged.
          if (secure_condition = bound_bool(@component['secure']))
            add_line "Group {"
            indent do
              add_line "if #{secure_condition} {"
              indent { add_line "SecureField(#{hint}, text: #{text_binding})" }
              add_line "} else {"
              indent { add_line "TextField(#{hint}, text: #{text_binding})" }
              add_line "}"
            end
            add_line "}"
          elsif is_secure
            add_line "SecureField(#{hint}, text: #{text_binding})"
          else
            add_line "TextField(#{hint}, text: #{text_binding})"
          end

          # The id on the field itself, before the styled placeholder and the
          # clear button go on (BaseViewConverter#identifier_placed_inside?).
          if (id_expr = inner_accessibility_identifier_expr)
            add_modifier_line ".accessibilityIdentifier(#{id_expr})"
          end

          # Apply font modifiers using helper
          apply_font_modifiers(@component, self)

          # textAlign
          if @component['textAlign']
            alignment = text_alignment_to_swiftui(@component['textAlign'])
            add_modifier_line ".multilineTextAlignment(#{alignment})"
          end

          # fontColor
          if @component['fontColor']
            color = get_swiftui_color(@component['fontColor'])
            add_modifier_line ".foregroundColor(#{color})"
          end

          # Placeholder styling. This used to emit a COMMENT saying SwiftUI
          # cannot style a placeholder — true of the bare `TextField(_:text:)`
          # and false of the library, which grew `styledPlaceholder` for
          # exactly this (TextFieldPlaceholderStyle.swift). TextView has
          # honoured the same three spellings for longer; the resolution rule
          # lives in the library so the two render paths cannot drift into two
          # pictures for one layout.
          #
          # The native field must be handed an EMPTY placeholder when the
          # overlay is used, or both would draw — that is done above, where
          # `hint` is chosen.
          if styled_placeholder?
            hint_color = @component['hintColor'] || @component['placeholderColor']
            style_args = []
            style_args << "hintColor: #{get_swiftui_color(hint_color)}" if hint_color
            style_args << "hintFont: #{name_operand(@component['hintFont'])}" if @component['hintFont']
            style_args << "hintFontSize: #{number_slot(@component['hintFontSize'])}" if @component['hintFontSize']
            style_args << "fontSize: #{number_slot(@component['fontSize'])}" if @component['fontSize']
            alignment = text_alignment_to_swiftui(@component['textAlign'] || 'left')
            add_modifier_line ".styledPlaceholder(#{hint_literal}, text: #{display_binding}, " \
                              "style: TextFieldPlaceholderStyle(#{style_args.join(', ')}), " \
                              "alignment: textFieldPlaceholderAlignment(for: #{alignment}))"
          end

          # `hintLineHeightMultiple` has no placeholder equivalent: the
          # overlay is one line and line height is a paragraph property.
          # TextView takes it because its placeholder can wrap.
          if @component['hintLineHeightMultiple']
            add_line "// hintLineHeightMultiple: #{@component['hintLineHeightMultiple']} - the TextField placeholder is single-line"
          end

          # textFieldStyle
          if @component['borderStyle']
            style = text_field_style(@component['borderStyle'])
            add_modifier_line ".textFieldStyle(#{style})"
          end

          # input type (keyboard type)
          if @component['input']
            keyboard_type = bound_keyboard_type(@component['input']) ||
                            input_to_keyboard_type(@component['input'])
            add_modifier_line ".keyboardType(#{keyboard_type})"
          end

          # contentType (for auto-fill). A binding is not one of the tokens
          # `map_content_type` knows, so it warned and froze the declaration
          # to `.textContentType(.none)`; the bound form carries the same
          # table into the Swift and resolves it there.
          if @component['contentType']
            content_type = bound_content_type(@component['contentType']) ||
                           map_content_type(@component['contentType'])
            add_modifier_line ".textContentType(#{content_type})"
          end

          # returnKeyType (submit label)
          if @component['returnKeyType']
            submit_label = bound_declared_enum(@component['returnKeyType'], 'returnKeyType',
                                               default: '.done', type: 'SubmitLabel') { |s| return_key_to_submit_label(s) } ||
                           return_key_to_submit_label(@component['returnKeyType'])
            add_modifier_line ".submitLabel(#{submit_label})"
          end

          # Secure text entry - input == 'password'
          if @component['input'] == 'password'
            # SecureField should be handled above, not here
          end

          # Disabled state. Literal only by design: the bound form is
          # TextFieldBindingHandler's job (it emits `.disabled(!<binding>)`),
          # so adding it here would double the machinery.
          if @component['enabled'] == false
            @modifier_bag.register(:disabled, ".disabled(true)")
          end

          # tintColor / caretAttributes（カーソル色の設定）
          caret_color_value = @component['tintColor'] || (@component['caretAttributes'] && @component['caretAttributes']['fontColor'])
          if caret_color_value
            caret_color = get_swiftui_color(caret_color_value)
            @modifier_bag.register(:tint_color, ".tint(#{caret_color})")
          end

          # textPaddingLeft（テキストの左パディング）
          if @component['textPaddingLeft']
            @modifier_bag.append(:padding, ".padding(.leading, #{number_slot(@component['textPaddingLeft'])})")
          end

          # Text change handler: wired into the field's binding above. It was
          # `.onChange(of: <binding>)`, which also fired for a programmatic
          # change of the value (ticket
          # sjui-ontextchange-fires-on-programmatic-data-change).
          if handler_reference?(@component['onTextChange']) && !display_binding.start_with?('$')
            add_line "// onTextChange requires data binding"
          end

          # FocusState support - sync with Data property for ViewModel control.
          #
          # Also where the focus handlers live. onFocus / onBeginEditing and
          # onBlur / onEndEditing are the web and UIKit names for the same two
          # moments; Compose wires all four (textfield_component: `onFocus = {
          # ... }`) and the SwiftUI codegen wired none, so a field declared with
          # them silently did nothing. Both names fire, in declaration order, so
          # a layout that sets one or the other or both behaves the same.
          # Written out rather than looped over a name list: the
          # attribute-coverage scan matches a literal `@component['name']`, so a
          # loop reads as "nobody consumes this" and the ledger keeps counting
          # the attribute as unimplemented after it is implemented.
          focus_handlers = [@component['onFocus'], @component['onBeginEditing']].compact
          blur_handlers = [@component['onBlur'], @component['onEndEditing']].compact

          focus_var = nil
          # `autoFocus` (2.3.22, ticket rjui-textfield-autofocus-read-but-not-defined):
          # the field takes the focus when the screen appears — its FocusState
          # set once it is on screen (the next run loop turn: a FocusState set
          # in the same pass as the view's first appearance is dropped by
          # SwiftUI inside a navigation transition).
          auto_focus = @component['autoFocus'] == true
          needs_focus_state = @component['id'] || focus_handlers.any? || blur_handlers.any? ||
                              clear_button_needs_focus? || auto_focus
          if needs_focus_state
            # No id: its position (position_name), not camelCased — `field`
            # was every id-less field's focus.
            field_id = @component['id'] ? to_camel_case(@component['id']) : position_name('field')
            focus_var = "#{field_id}IsFocused"

            @state_variables ||= []
            @state_variables << "@FocusState private var #{focus_var}: Bool"

            add_modifier_line ".focused($#{focus_var})"
            if @component['id']
              # Sync: Data -> FocusState
              add_modifier_line ".onChange(of: data.#{focus_var}) { _, newValue in"
              indent do
                add_line "#{focus_var} = newValue"
              end
              add_line "}"
            end
            # Sync: FocusState -> Data, plus the focus/blur handlers. Skipped when
            # the FocusState only exists to feed clearButtonMode — the closure
            # would have no body.
            if @component['id'] || focus_handlers.any? || blur_handlers.any?
              add_modifier_line ".onChange(of: #{focus_var}) { _, newValue in"
              indent do
                add_line "data.#{focus_var} = newValue" if @component['id']
                if focus_handlers.any? || blur_handlers.any?
                  add_line "if newValue {"
                  indent { focus_handlers.each { |h| add_line focus_handler_call(h) } }
                  add_line "} else {"
                  indent { blur_handlers.each { |h| add_line focus_handler_call(h) } }
                  add_line "}"
                end
              end
              add_line "}"
            end
          end

          if auto_focus
            add_modifier_line ".onAppear { DispatchQueue.main.async { #{focus_var} = true } }"
          end

          apply_clear_button_mode(text_binding, focus_var)

          apply_text_input_traits

          # Combined .onSubmit { } block — handles `nextFocus` (focus chain)
          # and/or `onSubmit` (user-defined handler). When both are set, focus
          # chain runs first then onSubmit handler fires, both inside the
          # single SwiftUI .onSubmit closure (SwiftUI does not expose
          # per-return-key slots like Compose's KeyboardActions).
          on_submit_body = []
          next_focus = name_slot('nextFocus', @component['nextFocus'])
          if @component['id'] && next_focus
            field_id = to_camel_case(@component['id'])
            focus_var = "#{field_id}IsFocused"
            next_field = to_camel_case(next_focus)
            next_focus_var = "#{next_field}IsFocused"
            on_submit_body << "data.#{focus_var} = false"
            on_submit_body << "data.#{next_focus_var} = true"
          end
          if @component['onSubmit']
            on_submit = @component['onSubmit']
            on_submit_body << if is_binding?(on_submit)
                                get_event_handler_invocation(on_submit, view_id)
                              else
                                "data.#{on_submit}?()"
                              end
          end
          unless on_submit_body.empty?
            add_modifier_line ".onSubmit {"
            indent do
              on_submit_body.each { |line| add_line line }
            end
            add_line "}"
          end

          # TextField manages its own padding/background/cornerRadius/border
          # Corresponding to Dynamic mode: TextFieldConverter.swift

          # Apply padding (internal spacing) first
          apply_padding

          # Apply frame constraints and size after padding
          apply_frame_constraints
          apply_frame_size

          # Apply background
          # disabledBackground while disabled, fixed or bound (disabled_aware_color)
          color = disabled_aware_color(@component['background'] && get_swiftui_color(@component['background']))
          if color
            @modifier_bag.register(:background, ".background(#{color})")
          end

          # Apply cornerRadius
          if @component['cornerRadius']
            @modifier_bag.register(:corner_radius, ".cornerRadius(#{padding_value(@component['cornerRadius'])})")
          end

          # Apply border (after cornerRadius, before margins)
          # `style_source: nil` — TextField.borderStyle is the UIKit chrome
          # vocabulary (roundedRect / line / bezel / none), a different
          # attribute from common.borderStyle, and `text_field_style` above
          # already handles it.
          if (border_code = border_overlay(style_source: nil))
            @modifier_bag.register(:border, border_code)
          end

          # The frames gate's measuring element (apply_conformance_frame): this
          # converter does not call apply_common_decorations, where the others get it.
          apply_conformance_frame
          # Apply margins (external spacing)
          apply_margins

          # Apply opacity
          alpha_value = attr_with_alias('opacity', 'alpha')
          @modifier_bag.register(:opacity, opacity_modifier(alpha_value)) if alpha_value

          # Apply shadow if needed
          if @component['shadow']
            shadow_code = build_shadow_modifier(@component['shadow'])
            @modifier_bag.register(:shadow, shadow_code) if shadow_code
          end

          # Apply clipping
          # A binding is truthy in Ruby, so this used to clip every
          # declaration that used one regardless of the property's value. The
          # bound form is ViewBindingHandler's now — SwiftJsonUI's
          # `clipToBounds(_:)` takes the flag as a PARAMETER, so it resolves
          # at render time instead of freezing at whatever the generator saw.
          # A literal keeps emitting `.clipped()`: same view, same bytes.
          if @component['clipToBounds'] == true || @component['clipToBounds'] == 'true'
            @modifier_bag.register(:clip_to_bounds, ".clipped()")
          end

          # Apply offset (shared with the base converter — see
          # `register_offset_modifier`; the copy here dropped bindings into
          # code position)
          register_offset_modifier

          # Apply hidden state — visibility:"invisible" shorthand: keep
          # layout space, hide drawing + accessibility (never collapse)
          hidden_value = @component['hidden']
          if hidden_value == true
            @modifier_bag.register(:hidden, ".opacity(0).accessibilityHidden(true)")
          elsif hidden_value.is_a?(String) && hidden_value.start_with?('@{') && hidden_value.end_with?('}')
            hidden_expr = SwiftUI::Binding::BindingExpression.swift_bool_expr(hidden_value[2..-2])
            @modifier_bag.register(:hidden, ".opacity(#{hidden_expr} ? 0 : 1).accessibilityHidden(#{hidden_expr})")
          end

          # userInteractionEnabled (the binding, too:
          # apply_binding_modifiers leaves it to this once it has run)
          register_hit_test_gate

          # Apply binding-specific modifiers
          apply_binding_modifiers

          generated_code
        end

        # A focus / blur handler, declared "string": '@{h}' or the bare name,
        # called as the data declares it. The name was written as given, so
        # '@{h}' became `data.@{h}?()`, which did not compile (ticket
        # sjui-textfield-focus-events-write-the-binding-braces).
        def focus_handler_call(handler)
          name = is_binding?(handler) ? extract_binding_property(handler) : to_camel_case(handler.to_s.strip)
          no_value_call(name)
        end

        private

        # Whether the layout asked for a placeholder that does not look like
        # the system one. Colour alone is enough — that is the spelling
        # consumers reach for most.
        def styled_placeholder?
          !!(@component['hintColor'] || @component['placeholderColor'] ||
             @component['hintFont'] || @component['hintFontSize'])
        end

        def text_field_style(style)
          case style
          when 'RoundedRect', 'roundedRect'
            '.roundedBorder'
          when 'none'
            '.plain'
          else
            '.automatic'
          end
        end

        def return_key_to_submit_label(return_key)
          case return_key
          when 'Done'
            '.done'
          when 'Go'
            '.go'
          when 'Next'
            '.next'
          when 'Return'
            '.return'
          when 'Search'
            '.search'
          when 'Send'
            '.send'
          when 'Continue'
            '.continue'
          when 'Join'
            '.join'
          when 'Route'
            '.route'
          else
            '.done'
          end
        end

        def add_state_variable(name, type, default_value)
          @state_variables ||= []
          @state_variables << "@State private var #{name}: #{type} = #{default_value}"
        end
        private

        # clearButtonMode — UIKit's `UITextField.ViewMode`. SwiftUI has no clear
        # button, so the library supplies the overlay
        # (TextFieldClearButton.swift); this decides whether it applies and
        # where the editing flag comes from.
        CLEAR_BUTTON_MODES = {
          'never' => '.never',
          'whileediting' => '.whileEditing',
          'unlessediting' => '.unlessEditing',
          'always' => '.always'
        }.freeze

        def clear_button_mode
          raw = @component['clearButtonMode']
          return nil unless raw.is_a?(String)

          CLEAR_BUTTON_MODES[raw.gsub('_', '').downcase]
        end

        # `whileEditing` / `unlessEditing` need the field's focus state, so they
        # force a @FocusState even on a field that would not otherwise have one.
        def clear_button_needs_focus?
          %w[.whileEditing .unlessEditing].include?(clear_button_mode)
        end

        def apply_clear_button_mode(text_binding, focus_var)
          mode = clear_button_mode
          return if mode.nil? || mode == '.never'

          args = ["mode: #{mode}", "text: #{text_binding}"]
          args << "isEditing: #{focus_var}" if focus_var && clear_button_needs_focus?
          @modifier_bag.append(:component_specific, ".textFieldClearButton(#{args.join(', ')})")
        end

        # autocapitalizationType / autocorrectionType / maxLength / fieldPadding.
        #
        # All four are declared, all four are honoured by Compose or UIKit, and
        # none were read here. The naming is UIKit's, but the concepts exist on
        # every platform — `.textInputAutocapitalization` and
        # `.autocorrectionDisabled` are the SwiftUI spellings.
        def apply_text_input_traits
          if (cap = @component['autocapitalizationType'])
            # Bound: the same table in the Swift, Optional — a value it does
            # not know leaves the platform's own default, as no modifier does.
            resolved = bound_declared_enum(cap, 'autocapitalizationType', default: nil,
                                           type: 'TextInputAutocapitalization') { |s| autocapitalization_literal(s) } ||
                       autocapitalization_literal(cap)
            @modifier_bag.append(
              :component_specific, ".textInputAutocapitalization(#{resolved})"
            ) if resolved
          end

          # `default` means "leave it to the platform" — the SSoT says so and
          # web deliberately emits nothing for it. Emitting
          # `.autocorrectionDisabled(false)` made `default` and `yes` the same
          # text, so the attribute reacted to being PRESENT and not to its
          # value (`jui conformance codegen-effect` C2/presence-only on ios).
          # Not emitting is how "the platform decides" is spelled.
          if (corr = @component['autocorrectionType']) && bound_value?(corr)
            # Bound: `default` and every "yes" spelling leave correction on,
            # which is what SwiftUI does with no modifier at all.
            disabled = bound_declared_enum(corr, 'autocorrectionType', default: 'false', type: '') do |s|
              %w[no none false off].include?(s.downcase) ? 'true' : 'false'
            end
            @modifier_bag.append(:component_specific, ".autocorrectionDisabled(#{disabled})")
          elsif corr
            case JsonUIShared::EnumSpelling.lowered(corr, 'TextField', 'autocorrectionType')
            when 'default'
              # nothing: SwiftUI's own default stands
            when 'no', 'none', 'false', 'off'
              @modifier_bag.append(:component_specific, '.autocorrectionDisabled(true)')
            else
              @modifier_bag.append(:component_specific, '.autocorrectionDisabled(false)')
            end
          end

          if (padding = @component['fieldPadding'])
            @modifier_bag.append(:padding, ".padding(#{number_slot(padding)})")
          end

          apply_max_length
        end

        def autocapitalization_literal(value)
          case JsonUIShared::EnumSpelling.lowered(value, 'TextField', 'autocapitalizationType')
          when 'none' then '.never'
          when 'words' then '.words'
          when 'sentences' then '.sentences'
          when 'allcharacters', 'characters' then '.characters'
          end
        end

        # maxLength — SwiftUI's TextField has no length limit, so it is enforced
        # by truncating on change. Compose passes it to the value filter and web
        # sets the `maxLength` attribute; here it needs a binding to write back
        # to, and without one there is nothing to truncate.
        def apply_max_length
          max_length = @component['maxLength']
          return if max_length.nil?
          # 0 is no limit (attribute_definitions): a written 0 cut every edit
          # to the empty string here, while Compose already skipped it.
          return if !bound_value?(max_length) && !max_length.to_i.positive?

          # (a lone `bind` arrives as `text`: JsonUIShared::BindFold at the dispatch)
          raw = @component['text'] || @component['value']
          return unless raw.is_a?(String) && is_binding?(raw)

          prop = extract_binding_property(raw)
          indent_str = "    " * (@indent_level + 1)
          if bound_value?(max_length)
            # A bound limit is read on each edit: 0 (or an unset value, which
            # resolves to 0) is no limit, and a limit that shrinks cuts the
            # text when it is next edited, not by itself.
            limit = bound_number(max_length, cast: 'Int')
            @modifier_bag.append(
              :on_text_change,
              ".onChange(of: data.#{prop}) { _, newValue in\n" \
              "#{indent_str}let limit = #{limit}\n" \
              "#{indent_str}if limit > 0 && newValue.count > limit {\n" \
              "#{indent_str}    data.#{prop} = String(newValue.prefix(limit))\n" \
              "#{indent_str}}\n" \
              "#{indent_str[0...-4]}}"
            )
            return
          end

          @modifier_bag.append(
            :on_text_change,
            ".onChange(of: data.#{prop}) { _, newValue in\n" \
            "#{indent_str}if newValue.count > #{max_length} {\n" \
            "#{indent_str}    data.#{prop} = String(newValue.prefix(#{max_length}))\n" \
            "#{indent_str}}\n" \
            "#{indent_str[0...-4]}}"
          )
        end
      end
    end
  end
end
