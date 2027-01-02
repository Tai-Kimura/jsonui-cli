# frozen_string_literal: true

require_relative 'text_component'
require_relative '../helpers/bound_value'
require_relative 'textfield_component'
require_relative '../helpers/modifier_builder'
require_relative '../helpers/binding_expression'
require_relative '../helpers/resource_resolver'
require_relative '../helpers/font_spec_helper'
require_relative '../../core/string_literals'
require_relative '../../core/enum_spelling'
require_relative '../helpers/text_input_write_back'

module KjuiTools
  module Compose
    module Components
      class TextViewComponent
        @counter ||= 0

        # returnKeyType's spellings with an ImeAction of their own on a
        # TextView (keyed lowercase; BoundValue.enum keys it by the SSoT
        # spelling). Every other declared spelling is ImeAction.Default.
        TEXT_VIEW_RETURN_KEY_IME_ACTION = {
          'done' => 'ImeAction.Done',
          'next' => 'ImeAction.Next'
        }.freeze

        # Per-file determinism: compose_builder calls this before each layout
        # so resolved_* local names don't drift with process build history.
        def self.reset_counter!
          @counter = 0
        end

        # One key of the `hintAttributes` object, if it is there.
        def self.hint_attr(json_data, key)
          attrs = json_data['hintAttributes']
          attrs.is_a?(Hash) ? attrs[key] : nil
        end

        def self.build_placeholder(json_data, placeholder, depth, required_imports)
          # The flat fallbacks are written out rather than looked up by a passed
          # key name: the coverage scan matches literal single-quoted attribute
          # reads, so an indirected one reads as "nobody consumes this" — which
          # is exactly what happened to hintLineHeightMultiple when this method
          # was first refactored.
          color = hint_attr(json_data, 'fontColor') || json_data['hintColor']
          size = hint_attr(json_data, 'fontSize') || json_data['hintFontSize']
          font = hint_attr(json_data, 'font') || json_data['hintFont']
          multiple = hint_attr(json_data, 'lineHeightMultiple') || json_data['hintLineHeightMultiple']

          args = []
          args << "text = #{placeholder}"
          # No hintColor takes TextField's default (ticket
          # kjui-textview-hint-without-hintcolor-takes-material-default):
          # Material's own placeholder colour is another one, and a third while
          # disabled.
          required_imports&.add(:configuration) unless color
          args << "color = #{color ? Helpers::ResourceResolver.process_color(color, required_imports) : 'Configuration.TextField.defaultPlaceholderColor'}"
          hint_drawn = size ? Helpers::FontScale.wrap(Helpers::BoundValue.sp(size), json_data, required_imports) : nil
          args << "fontSize = #{hint_drawn}" if size
          args << "letterSpacing = #{Helpers::FontScale.letter_spacing(json_data, required_imports)}" if size
          if (weight = font_weight_for(font))
            required_imports&.add(:font_weight)
            args << "fontWeight = #{weight}"
          end
          if multiple
            # Compose has no multiplier, so it resolves against the hint's own
            # size (falling back to the field's, then M3 bodyLarge's 16).
            # The style derives from LocalTextStyle — a bare TextStyle()
            # discarded the M3 placeholder typography (the theme-destruction
            # class; the dynamic component mirrors this exactly).
            required_imports&.add(:local_text_style)
            base_size = size || json_data['fontSize'] || 16
            line_height_sp = if Helpers::BoundValue.bound?(base_size) || Helpers::BoundValue.bound?(multiple)
                               # `"@{v}".to_f` is 0.0: a bound size or multiple froze the
                               # line height at 0.sp. Lifted into the emit instead.
                               "(#{Helpers::BoundValue.float(base_size, fallback: 16)} * " \
                                 "#{Helpers::BoundValue.float(multiple, fallback: 1)}).sp"
                             else
                               "#{format_sp(base_size.to_f * multiple.to_f)}.sp"
                             end
            args << "style = LocalTextStyle.current.copy(lineHeight = #{Helpers::FontScale.line_height(json_data, required_imports, font: hint_drawn, line: line_height_sp)})"
          elsif hint_drawn
            # The theme's line by the text size rule as the size is (ticket
            # kjui-theme-line-height-scales-under-font-scaling-false); an undeclared hint size follows the system,
            # and so does its line.
            required_imports&.add(:local_text_style)
            args << "style = LocalTextStyle.current.copy(lineHeight = #{Helpers::FontScale.line_height(json_data, required_imports, font: hint_drawn)})"
          end

          code = "\n" + indent("placeholder = {", depth + 1)
          code += "\n" + indent("Text(", depth + 2)
          code += args.map { |a| "\n" + indent("#{a},", depth + 3) }.join
          code = code.chomp(',')
          code += "\n" + indent(")", depth + 2)
          code += "\n" + indent("},", depth + 1)
          code
        end

        # 19.599999999999998.sp is float noise, not a measurement.
        def self.format_sp(value)
          rounded = value.round(2)
          rounded == rounded.to_i ? rounded.to_i.to_s : rounded.to_s
        end

        # `font` on a hint carries a weight name, the same way IconLabel's does.
        WEIGHT_NAMES = {
          'thin' => 'FontWeight.Thin', 'extralight' => 'FontWeight.ExtraLight',
          'light' => 'FontWeight.Light', 'normal' => 'FontWeight.Normal',
          'regular' => 'FontWeight.Normal', 'medium' => 'FontWeight.Medium',
          'semibold' => 'FontWeight.SemiBold', 'bold' => 'FontWeight.Bold',
          'extrabold' => 'FontWeight.ExtraBold', 'heavy' => 'FontWeight.ExtraBold',
          'black' => 'FontWeight.Black'
        }.freeze

        def self.font_weight_for(font)
          font.is_a?(String) ? WEIGHT_NAMES[font.downcase] : nil
        end

        def self.next_resolved_var
          @counter += 1
          "resolved_textview#{@counter}"
        end

        def self.generate(json_data, depth, required_imports = nil, parent_type = nil)
          # TextView is multi-line text input (like TextArea)
          # Uses 'text' for value and supports both 'hint' and 'placeholder' (hint is primary)
          value = process_data_binding(json_data['text'] || '')
          placeholder_text = json_data['hint'] || json_data['placeholder'] || ''
          placeholder = placeholder_text.empty? ? nil : Helpers::ResourceResolver.process_text(placeholder_text, required_imports)

          # Check if we need to wrap in Box for margins
          has_margins = json_data['margins'] || json_data['topMargin'] || json_data['bottomMargin'] ||
                       json_data['leftMargin'] || json_data['rightMargin']

          # Always use CustomTextField
          required_imports&.add(:custom_textfield)

          # For data-bound TextViews, use a local remember state to avoid
          # BasicTextField resetting on async StateFlow recomposition.
          code = ""
          has_data_binding = json_data['text'] && json_data['text'].match(/@\{([^}]+)\}/)
          local_state_var = nil

          # TextFieldState-based API (Compose BOM 2026.03.00+)
          required_imports&.add(:text_field_state)
          required_imports&.add(:launched_effect)
          # Named by the node's id, else its position (view_id): the fixed
          # `textview` gave two id-less TextViews in one scope the same `val`.
          state_var = "textFieldState_#{Helpers::ModifierBuilder.view_id(json_data)}"
          code += indent("val #{state_var} = rememberTextFieldState(initialText = #{value})", depth) + "\n"

          if has_data_binding
            variable = extract_variable_name(json_data['text'])
            view_id = Helpers::ModifierBuilder.view_id(json_data)
            # Sync state → external
            write = "viewModel.updateData(mapOf(\"#{variable}\" to newValue))"
            handler_calls = if json_data['onTextChange']
              handler = Helpers::ModifierBuilder.is_binding?(json_data['onTextChange']) ? json_data['onTextChange'] : "@{#{json_data['onTextChange']}}"
              [Helpers::ModifierBuilder.get_event_handler_invocation(handler, view_id, 'newValue')]
            else
              []
            end
            Helpers::TextInputWriteBack.lines(state_var, value, [write] + handler_calls, required_imports).each do |line|
              code += indent(line, depth) + "\n"
            end
          elsif json_data['onTextChange']
            view_id = Helpers::ModifierBuilder.view_id(json_data)
            # The text's changes, not its first value: a LaunchedEffect keyed
            # on the text runs on its first composition too, and with no bound
            # value to compare against this branch called onTextChange once
            # when the screen was drawn (kjui-text-change-is-called-on-display-
            # without-a-text-binding; the bound branch above compares, and
            # KotlinJsonUI Dynamic calls it for an edit only).
            required_imports&.add(:snapshot_flow)
            required_imports&.add(:flow_drop)
            if Helpers::ModifierBuilder.is_binding?(json_data['onTextChange'])
              handler_call = Helpers::ModifierBuilder.get_event_handler_invocation(json_data['onTextChange'], view_id, 'newValue')
              code += indent("LaunchedEffect(#{state_var}) { snapshotFlow { #{state_var}.text.toString() }.drop(1).collect { newValue -> #{handler_call} } }", depth) + "\n"
            else
              code += indent("LaunchedEffect(#{state_var}) { snapshotFlow { #{state_var}.text.toString() }.drop(1).collect { newValue -> #{Helpers::ModifierBuilder.get_event_handler_invocation("@{#{json_data['onTextChange']}}", view_id, 'newValue')} } }", depth) + "\n"
            end
          end

          # Build FontSpec resolve block ahead of CustomTextField(...) so the
          # textStyle parameter can reference the resolved local. Emits only when
          # at least one font attribute is set.
          # Always, a font attribute or not: every text goes through the app's fontProvider (the requester's P1,
          # ticket jui-font-provider-not-reached-without-font-attributes-android-web).
          tv_font_args = Helpers::FontSpecHelper.with_drawn_weight(
            Helpers::FontSpecHelper.build_font_spec_args(json_data, required_imports), required_imports
          )
          tv_resolved_var = next_resolved_var
          code += Helpers::FontSpecHelper.emit_resolve_block(tv_resolved_var, tv_font_args, depth, required_imports) + "\n"

          # ViewModel-driven focus binding — same wiring as TextFieldComponent
          # (kjui-textfield-isfocused-focus-binding-not-generated, extended to
          # TextView): every TextView with an `id` gets a FocusRequester plus
          # data.<id>IsFocused wiring. The Data property is auto-added by
          # DataModelUpdater. (TextView has no fieldId focus chain.)
          focus_prop = json_data['id'] ? "#{snake_to_camel(json_data['id'])}IsFocused" : nil
          if focus_prop
            required_imports&.add(:focus_requester)
            required_imports&.add(:remember)
            required_imports&.add(:launched_effect)
            required_imports&.add(:software_keyboard_controller)
            code += indent("val focusRequester_#{json_data['id']} = remember { FocusRequester() }", depth) + "\n"
            code += indent("val keyboardController_#{json_data['id']} = LocalSoftwareKeyboardController.current", depth) + "\n"
            code += indent("LaunchedEffect(data.#{focus_prop}) { if (data.#{focus_prop}) { focusRequester_#{json_data['id']}.requestFocus(); keyboardController_#{json_data['id']}?.show() } }", depth) + "\n"
          end
          # `autoFocus` (2.3.22, as TextFieldComponent): the field takes the
          # focus when the screen appears, and the soft keyboard is asked for. Its requester is the id's, or one
          # named by its position (view_id) for a field with no id.
          auto_focus_requester = nil
          if json_data['autoFocus'] == true
            auto_focus_requester = focus_prop ? json_data['id'] : Helpers::ModifierBuilder.view_id(json_data).to_s.gsub(/[^A-Za-z0-9_]/, '_')
            required_imports&.add(:focus_requester)
            required_imports&.add(:remember)
            required_imports&.add(:launched_effect)
            code += indent("val focusRequester_#{auto_focus_requester} = remember { FocusRequester() }", depth) + "\n" unless focus_prop
            required_imports&.add(:software_keyboard_controller)
            code += indent("val autoFocusKeyboard_#{auto_focus_requester} = LocalSoftwareKeyboardController.current", depth) + "\n"
            code += indent("LaunchedEffect(Unit) { focusRequester_#{auto_focus_requester}.requestFocus(); autoFocusKeyboard_#{auto_focus_requester}?.show() }", depth) + "\n"
          end

          if has_margins
            required_imports&.add(:box)
            code += indent("CustomTextFieldWithMargins(", depth)
          else
            code += indent("CustomTextField(", depth)
          end

          code += "\n" + indent("state = #{state_var},", depth + 1)

          # For CustomTextFieldWithMargins, we need to specify modifiers differently
          if has_margins
            # Box modifier with margins
            box_modifiers = []
            box_modifiers.concat(Helpers::ModifierBuilder.build_margins(json_data))
            box_modifiers.concat(Helpers::ModifierBuilder.build_weight(json_data, parent_type))
            # A text field is a control whose own tap focuses it: an outer
            # `.clickable` replaced that action for TalkBack (Compose applies a
            # node's semantics innermost first; a later action wins), so a
            # screen-reader user could not reach the field. iOS codegen
            # attaches no tap to a text field and calls no onClick; the tap
            # rule's shape for it is `none`. So the declared onClick is not
            # called here (kjui-dynamic-components-that-skip-the-common-
            # modifiers, item A); the gestures and the blocker stay.
            box_modifiers.concat(Helpers::ModifierBuilder.build_control_clickable(json_data, required_imports, enabled_on_node: false))
            if box_modifiers.any?
              code += "\n" + indent("boxModifier = Modifier", depth + 1)
              box_modifiers.each do |mod|
                code += "\n" + indent("    #{mod}", depth + 1)
              end
              code += ","
            end

            # TextField modifier
            textfield_modifiers = []
            # Size - default to fillMaxWidth for text areas.
            # When flexible, the height is governed by the heightIn(min)
            # emitted below — strip the height keys so build_size does not
            # also emit a fixed .height() that would pin the constraints
            # and neutralize the flexible bound.
            size_source = json_data['flexible'] ? json_data.reject { |k, _| %w[height minHeight maxHeight].include?(k) } : json_data
            if json_data['width'] == 'matchParent' || !json_data['width']
              textfield_modifiers << ".fillMaxWidth()"
            else
              textfield_modifiers.concat(Helpers::ModifierBuilder.build_size(size_source, parent_type, required_imports))
            end

            # Height for multi-line — where the size builder above did not
            # already take it (TextViewComponent.height_taken_by_size?).
            if height_taken_by_size?(json_data)
              # the declared height is in the size stage
            elsif json_data['flexible']
              # flexible: height adjusts to content within min/max bounds
              min_h = json_data['minHeight'] || json_data['height'] || 24
              if json_data['maxHeight']
                textfield_modifiers << ".heightIn(min = #{Helpers::BoundValue.dp(min_h)}, max = #{Helpers::BoundValue.dp(json_data['maxHeight'])})"
              else
                textfield_modifiers << ".heightIn(min = #{Helpers::BoundValue.dp(min_h)})"
              end
            elsif json_data['height']
              if json_data['height'] == 'matchParent'
                textfield_modifiers << ".fillMaxHeight()"
              elsif json_data['height'] == 'wrapContent'
                textfield_modifiers << ".wrapContentHeight()"
              else
                textfield_modifiers << ".height(#{Helpers::BoundValue.dp(json_data['height'])})"
              end
            else
              # Default height for text area
              textfield_modifiers << ".height(120.dp)"
            end

            textfield_modifiers.concat(Helpers::ModifierBuilder.build_offset(json_data, required_imports))
            # testTag after the box's margins and the offset, before alpha: the
            # tagged box (resource-id bounds, TalkBack focus) is the drawn
            # field. Ticket kjui-a11y-bounds-of-a-margined-view-include-its-margin.
            textfield_modifiers.concat(Helpers::ModifierBuilder.build_test_tag(json_data, required_imports))
            textfield_modifiers.concat(Helpers::ModifierBuilder.build_alpha(json_data, required_imports))
            textfield_modifiers.concat(Helpers::ModifierBuilder.build_shadow(json_data, required_imports, shape: TextFieldComponent.shadow_outline(json_data, required_imports)))
            # No clickable stage here: the Box around the field carries it
            # (its gestures and blocker, box_modifiers above). The field
            # carried a second copy — two long-press detectors, two blockers
            # (kjui-dynamic-components-that-skip-the-common-modifiers, B3).
            textfield_modifiers.concat(Helpers::ModifierBuilder.build_padding(json_data))
            if focus_prop
              required_imports&.add(:focus_changed)
              textfield_modifiers << ".onFocusChanged { if (it.isFocused != data.#{focus_prop}) viewModel.updateData(mapOf(\"#{focus_prop}\" to it.isFocused)) }"
              textfield_modifiers << ".focusRequester(focusRequester_#{json_data['id']})"
            end
            textfield_modifiers << ".focusRequester(focusRequester_#{auto_focus_requester})" if auto_focus_requester && !focus_prop

            if textfield_modifiers.any?
              code += "\n" + indent("textFieldModifier = Modifier", depth + 1)
              textfield_modifiers.each do |mod|
                code += "\n" + indent("    #{mod}", depth + 1)
              end
              code += ","
            end
          else
            # Regular modifiers for CustomTextField
            modifiers = []

            # Size - default to fillMaxWidth for text areas (same
            # flexible-height stripping as the margins branch above).
            size_source = json_data['flexible'] ? json_data.reject { |k, _| %w[height minHeight maxHeight].include?(k) } : json_data
            if json_data['width'] == 'matchParent' || !json_data['width']
              modifiers << ".fillMaxWidth()"
            else
              modifiers.concat(Helpers::ModifierBuilder.build_size(size_source, parent_type, required_imports))
            end

            # Height for multi-line — where the size builder above did not
            # already take it (height_taken_by_size?).
            if height_taken_by_size?(json_data)
              # the declared height is in the size stage
            elsif json_data['flexible']
              min_h = json_data['minHeight'] || json_data['height'] || 24
              if json_data['maxHeight']
                modifiers << ".heightIn(min = #{Helpers::BoundValue.dp(min_h)}, max = #{Helpers::BoundValue.dp(json_data['maxHeight'])})"
              else
                modifiers << ".heightIn(min = #{Helpers::BoundValue.dp(min_h)})"
              end
            elsif json_data['height']
              if json_data['height'] == 'matchParent'
                modifiers << ".fillMaxHeight()"
              elsif json_data['height'] == 'wrapContent'
                modifiers << ".wrapContentHeight()"
              else
                modifiers << ".height(#{Helpers::BoundValue.dp(json_data['height'])})"
              end
            else
              # Default height for text area
              modifiers << ".height(120.dp)"
            end

            modifiers.concat(Helpers::ModifierBuilder.build_margins(json_data))
            modifiers.concat(Helpers::ModifierBuilder.build_offset(json_data, required_imports))
            # testTag after margins and offset, before alpha: the tagged box (resource-id
            # bounds, TalkBack focus) is the drawn box. Ticket
            # kjui-a11y-bounds-of-a-margined-view-include-its-margin.
            modifiers.concat(Helpers::ModifierBuilder.build_test_tag(json_data, required_imports))
            modifiers.concat(Helpers::ModifierBuilder.build_alpha(json_data, required_imports))
            modifiers.concat(Helpers::ModifierBuilder.build_shadow(json_data, required_imports, shape: TextFieldComponent.shadow_outline(json_data, required_imports)))
            # A text field is a control whose own tap focuses it: an outer
            # `.clickable` replaced that action for TalkBack (Compose applies a
            # node's semantics innermost first; a later action wins), so a
            # screen-reader user could not reach the field. iOS codegen
            # attaches no tap to a text field and calls no onClick; the tap
            # rule's shape for it is `none`. So the declared onClick is not
            # called here (kjui-dynamic-components-that-skip-the-common-
            # modifiers, item A); the gestures and the blocker stay.
            modifiers.concat(Helpers::ModifierBuilder.build_control_clickable(json_data, required_imports, enabled_on_node: true))
            modifiers.concat(Helpers::ModifierBuilder.build_padding(json_data))
            modifiers.concat(Helpers::ModifierBuilder.build_weight(json_data, parent_type))
            if focus_prop
              required_imports&.add(:focus_changed)
              modifiers << ".onFocusChanged { if (it.isFocused != data.#{focus_prop}) viewModel.updateData(mapOf(\"#{focus_prop}\" to it.isFocused)) }"
              modifiers << ".focusRequester(focusRequester_#{json_data['id']})"
            end
            modifiers << ".focusRequester(focusRequester_#{auto_focus_requester})" if auto_focus_requester && !focus_prop

            if modifiers.any?
              code += "\n" + indent("modifier = Modifier", depth + 1)
              modifiers.each do |mod|
                code += "\n" + indent("    #{mod}", depth + 1)
              end
              code += ","
            end
          end

          # Placeholder, styled from `hintAttributes` (the object form) or the
          # flat `hint*` keys. The object wins per key, which is the precedence
          # the SwiftUI converter uses; only lineHeight was honoured here before,
          # so a hint colour or size was silently dropped.
          if placeholder
            code += build_placeholder(json_data, placeholder, depth, required_imports)
          end

          # Container inset - internal padding.
          #
          # `edgeInset` is the UIKit spelling of the same content inset and the
          # Compose TextView path read only `containerInset`, so the alias
          # reached nothing (plan 49 lane C; E retracted the "Compose Text has
          # no edgeInset" deprecation on 2026-08-05 — Label already maps it to
          # `.padding()` in both codegen and the dynamic renderer, so it was
          # unimplemented here, not impossible). sjui reads the same pair
          # (`textview_converter.rb:166`). Array shapes of 1/2/4 are all
          # accepted, matching the declaration.
          inset = json_data['containerInset'] || json_data['edgeInset']
          if inset
            if inset.is_a?(Array) && inset.length == 4
              code += "\n" + indent("contentPadding = PaddingValues(top = #{Helpers::BoundValue.dp(inset[0])}, end = #{Helpers::BoundValue.dp(inset[1])}, bottom = #{Helpers::BoundValue.dp(inset[2])}, start = #{Helpers::BoundValue.dp(inset[3])}),", depth + 1)
            elsif inset.is_a?(Array) && inset.length == 2
              code += "\n" + indent("contentPadding = PaddingValues(vertical = #{Helpers::BoundValue.dp(inset[0])}, horizontal = #{Helpers::BoundValue.dp(inset[1])}),", depth + 1)
            elsif inset.is_a?(Array) && inset.length == 1
              code += "\n" + indent("contentPadding = PaddingValues(#{Helpers::BoundValue.dp(inset[0])}),", depth + 1)
            elsif inset.is_a?(Numeric)
              code += "\n" + indent("contentPadding = PaddingValues(#{Helpers::BoundValue.dp(inset)}),", depth + 1)
            end
          end

          # Shape with corner radius
          if json_data['cornerRadius']
            required_imports&.add(:shape)
            # A bound cornerRadius is an expression (BoundValue.dp); `@{r}` was
            # written into the Kotlin as `RoundedCornerShape(@{r}.dp)` (B8).
            code += "\n" + indent("shape = RoundedCornerShape(#{Helpers::BoundValue.dp(json_data['cornerRadius'])}),", depth + 1)
          end

          # tintColor is the cursor's colour (the accent of the operable parts —
          # 1.9.0): CustomTextField's cursorColor, as the TextField passes it.
          if json_data['tintColor']
            cursor_color = Helpers::ResourceResolver.process_color(json_data['tintColor'], required_imports)
            code += "\n" + indent("cursorColor = #{cursor_color},", depth + 1)
          end

          # Background colors
          if json_data['background']
            bg_color = Helpers::ResourceResolver.process_color(json_data['background'], required_imports)
            code += "\n" + indent("backgroundColor = #{bg_color},", depth + 1)
          end
          if (disabled_bg = Helpers::ModifierBuilder.field_disabled_background(json_data, required_imports))
            code += "\n" + indent("disabledBackgroundColor = #{disabled_bg},", depth + 1)
          end

          # highlightBackground is not the focused background (jsonui-cli
          # 1.9.0): it is the colour while `highlighted` holds, which only a
          # View declares. Read as the focus colour it had a meaning no other
          # platform gave it (no layout on the consumer faces wrote it).

          # Border color for outlined text fields
          if json_data['borderColor']
            border_color = Helpers::ResourceResolver.process_color(json_data['borderColor'], required_imports)
            code += "\n" + indent("borderColor = #{border_color},", depth + 1)
          end

          # Set isOutlined flag (TextView usually wants outlined style)
          code += "\n" + indent("isOutlined = true,", depth + 1)

          # The outline's width, as on a TextField. The outline stays on here, so
          # a 0 is a width: the field draws no line for it. A bound one with no
          # value yet is Material's 1.
          border_width = json_data['borderWidth']
          unless border_width.nil?
            code += "\n" + indent("borderWidth = #{Helpers::BoundValue.dp(border_width, fallback: 1)},", depth + 1)
          end

          # Max lines for TextView
          if json_data['maxLines']
            code += "\n" + indent("maxLines = #{Helpers::BoundValue.int_arg(json_data['maxLines'], fallback: 1)},", depth + 1)
          else
            # Default to multiple lines
            code += "\n" + indent("maxLines = Int.MAX_VALUE,", depth + 1)
          end

          # Single line false for multi-line
          code += "\n" + indent("singleLine = false,", depth + 1)

          # Line break mode (overflow handling)
          if json_data['lineBreakMode']
            # Note: For multi-line TextField, overflow is less relevant
            # but we include it for completeness
            case JsonUIShared::EnumSpelling.lowered(json_data['lineBreakMode'], 'TextView', 'lineBreakMode')
            when 'clip'
              code += "\n" + indent("// lineBreakMode: clip", depth + 1)
            when 'tail', 'truncatetail'
              code += "\n" + indent("// lineBreakMode: truncate tail", depth + 1)
            when 'head', 'truncatehead'
              code += "\n" + indent("// lineBreakMode: truncate head", depth + 1)
            when 'middle', 'truncatemiddle'
              code += "\n" + indent("// lineBreakMode: truncate middle", depth + 1)
            when 'wordwrap', 'word'
              code += "\n" + indent("// lineBreakMode: word wrap (default)", depth + 1)
            when 'charwrap', 'char'
              code += "\n" + indent("// lineBreakMode: character wrap", depth + 1)
            end
          end

          # Text styling — font attrs flow through Configuration.Font.resolve(FontSpec(...)).
          # fontColor stays inline as it's not part of the FontSpec contract.
          # `textAlign` is declared on TextView and read by nobody on Compose
          # (plan 49 lane C: TextView.textAlign). It belongs in the same
          # TextStyle the font attrs already build, and reuses Label's
          # vocabulary rather than growing a fourth copy of it.
          tv_align = json_data['textAlign'] &&
                     TextComponent.compose_text_align(json_data['textAlign'], json_data['type'] || 'TextView')
          # The field's text style, a bare TextStyle (as the Dynamic TextView's), with the provider's slots over it
          # (the requester's P1: every text goes through the app's fontProvider):
          # - with a font attribute, the resolved font with the current style under each null slot, as before;
          # - with none, Configuration.TextField.defaultFontSize, as KotlinJsonUI's Dynamic TextView draws it
          #   (shared/core/font_scale_vectors.json rule.noFontSize: Android TextField and TextView 14), by its
          #   fontScaling / maxFontScale when it declares them, and a slot the provider leaves null unset (ticket
          #   kjui-textview-default-size-differs-from-dynamic; codegen parity, run 43488822719). No line height: on a
          #   bare TextStyle the field's line is the font's own, which follows the size drawn.
          tv_has_font = tv_font_args[:has_any]
          required_imports&.add(:text_style)
          style_parts = if tv_has_font
                          Helpers::FontSpecHelper.style_arg_fragments(tv_resolved_var, required_imports, json_data)
                        else
                          required_imports&.add(:configuration)
                          Helpers::FontSpecHelper.style_arg_fragments(tv_resolved_var, required_imports, json_data,
                                                                      default_size: 'Configuration.TextField.defaultFontSize.sp',
                                                                      unset: true)
                        end
          if json_data['fontColor']
            font_color = Helpers::ResourceResolver.process_color(json_data['fontColor'], required_imports)
            style_parts << "color = #{font_color}"
          end
          if tv_align
            required_imports&.add(:text_align)
            style_parts << "textAlign = #{tv_align}"
          end
          code += "\n" + indent("textStyle = TextStyle(#{style_parts.join(', ')}),", depth + 1)

          # Keyboard options
          keyboard_options = []

          # keyboardType
          if json_data['keyboardType'] || json_data['input']
            required_imports&.add(:keyboard_type)
            input_type = json_data['keyboardType'] || json_data['input']
            # A keyboardType alias (`numberPad`, `emailAddress`, `text`, ...) by
            # its canonical spelling: a Style reaches here without `jui
            # build`'s normalizer, and the table is keyed by canonical names.
            if json_data['keyboardType']
              input_type = JsonUIShared::EnumSpelling.canonical(input_type, 'TextView', 'keyboardType')
            end
            keyboard_type = Helpers::BoundValue.enum(
              # Through the accessor, not the constant: TextView emits the
              # same member names from the same table, so it is under the same
              # Compose version floor (TextFieldComponent.input_keyboard_table).
              input_type, TextFieldComponent.input_keyboard_table,
              bound_default: 'KeyboardType.Text',
              declared: ['TextView', json_data['keyboardType'] ? 'keyboardType' : 'input']
            )
            keyboard_options << "keyboardType = #{keyboard_type}" if keyboard_type
          end

          if json_data['returnKeyType']
            required_imports&.add(:ime_action)
            # A bound value reads through the same table as a written one; a
            # value outside it is ImeAction.Default either way.
            ime_action = Helpers::BoundValue.enum(
              json_data['returnKeyType'], TEXT_VIEW_RETURN_KEY_IME_ACTION,
              default: 'ImeAction.Default', declared: %w[TextView returnKeyType]
            )
            keyboard_options << "imeAction = #{ime_action}"
          end

          # From here down, argument chunks carry their own trailing comma and
          # comment chunks carry none — the earlier args (isOutlined, maxLines,
          # singleLine, textStyle) already end with "," so a leading ",\n" here
          # doubled the comma (`singleLine = false,,`) whenever textStyle was
          # absent: broken Kotlin. Comments are transparent between args as
          # long as every arg line supplies its own separator.
          if keyboard_options.any?
            required_imports&.add(:keyboard_type)
            code += "\n" + indent("keyboardOptions = KeyboardOptions(#{keyboard_options.join(', ')}),", depth + 1)
          end

          # scrollEnabled - controls vertical scroll within TextView
          if json_data.key?('scrollEnabled')
            # In Compose, scrolling is controlled via verticalScroll modifier
            # For TextField, we just note it - actual implementation may need custom handling
            if json_data['scrollEnabled'] == false
              code += "\n" + indent("// scrollEnabled = false - scrolling disabled", depth + 1)
            end
          end

          # hideOnFocused - hide placeholder when focused
          # Note: Compose TextField hides placeholder by default when there's text
          # This is primarily for when you want different behavior
          if json_data.key?('hideOnFocused')
            code += "\n" + indent("// hideOnFocused = #{Helpers::ModifierBuilder.comment_text(json_data['hideOnFocused'])}", depth + 1)
          end

          # Enabled state (boolean value context: supports `??` default and
          # `@{!flag}` negation via the canonical binding parser).
          #
          # `editable` rides the same argument. It was declared on TextView and
          # read by nobody on Compose — only `lib/xml`, which is frozen (plan
          # 49 lane C: TextView.editable). Compose's own `readOnly` would be
          # the closer word, but `CustomTextField` (KotlinJsonUI, another
          # lane's file) does not expose it, and sjui already settled the
          # semantic by mapping `editable: false` onto `.disabled`. So the two
          # flags AND together into the one argument the library does expose.
          if json_data.key?('enabled') || json_data.key?('editable')
            enabled_state = json_data.key?('enabled') ? Helpers::BoundValue.bool(json_data['enabled']) : :on
            editable_state = json_data.key?('editable') ? Helpers::BoundValue.bool(json_data['editable']) : :on
            combined = Helpers::BoundValue.all_of(enabled_state, editable_state)
            expr = case combined
                   when :on then 'true'
                   when :off then 'false'
                   else combined
                   end
            code += "\n" + indent("enabled = #{expr},", depth + 1)
          end

          # Remove trailing comma and close
          if code.end_with?(',')
            code = code[0..-2]
          end

          code += "\n" + indent(")", depth)
          code
        end

        private

        def self.process_data_binding(text)
          return quote(text) unless text.is_a?(String)

          if (inner = Helpers::BindingExpression.extract_inner(text))
            # Two-way context: flat path only (a `??` default here is a
            # validator error — binding-two-way-complex); shared parse via
            # BindingExpression.
            "data.#{Helpers::BindingExpression.two_way_path(inner)}"
          else
            quote(text)
          end
        end

        def self.extract_variable_name(text)
          if text && text.match(/@\{([^}]+)\}/)
            $1.split('.').last
          else
            'value'
          end
        end

        # snake_case id -> lowerCamel property stem. MUST stay in sync with
        # DataModelUpdater#snake_to_camel — both derive the <id>IsFocused name.
        def self.snake_to_camel(str)
          parts = str.split('_')
          parts[0] + parts[1..].map(&:capitalize).join
        end

        # A Kotlin string literal — the one escaper (`$` included).
        def self.quote(text)
          JsonUIShared::StringLiterals.kotlin(text)
        end

        # The size builder takes the declared height when it runs — a declared
        # width (not matchParent) sends the node through it — unless the
        # height is flexible (stripped from what it reads). Then the fixed
        # `.height(N)` below it was the same height again: `.requiredHeight(120.dp)
        # .height(120.dp)` (kjui-dynamic-components-that-skip-the-common-modifiers, B3).
        def self.height_taken_by_size?(json_data)
          width = json_data['width']
          width && width != 'matchParent' && !json_data['flexible'] && !json_data['height'].nil?
        end

        def self.indent(text, level)
          return text if level == 0
          spaces = '    ' * level
          text.split("\n").map { |line|
            line.empty? ? line : spaces + line
          }.join("\n")
        end
      end
    end
  end
end
