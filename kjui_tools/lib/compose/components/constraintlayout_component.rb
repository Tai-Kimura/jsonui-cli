# frozen_string_literal: true

require_relative '../helpers/modifier_builder'
require_relative '../helpers/resource_resolver'
require_relative '../helpers/font_spec_helper'

module KjuiTools
  module Compose
    module Components
      class ConstraintLayoutComponent
        # Per-file determinism: compose_builder calls this before each layout
        # so resolved_* local names don't drift with process build history.
        def self.reset_counter!
          @counter = 0
        end

        def self.generate(json_data, depth, required_imports = nil, parent_type = nil, is_root: false)
          required_imports&.add(:constraint_layout)

          # Check if any child has relative positioning attributes
          children = json_data['child'] || []
          children = [children] unless children.is_a?(Array)

          has_constraints = children.any? { |child| has_relative_positioning?(child) }

          if has_constraints
            generate_constraint_layout(json_data, children, depth, required_imports, parent_type, is_root: is_root)
          else
            # Fall back to regular Box/Column/Row
            Components::ContainerComponent.generate(json_data, depth, required_imports, parent_type, is_root: is_root)
          end
        end
        
        private
        
        def self.has_relative_positioning?(component)
          return false unless component.is_a?(Hash)
          
          relative_attrs = [
            'alignTopOfView', 'alignBottomOfView', 'alignLeftOfView', 'alignRightOfView',
            'alignTopView', 'alignBottomView', 'alignLeftView', 'alignRightView',
            'alignCenterVerticalView', 'alignCenterHorizontalView',
            'alignTop', 'alignBottom', 'alignLeft', 'alignRight',
            'centerHorizontal', 'centerVertical', 'centerInParent'
          ]
          
          relative_attrs.any? { |attr| component[attr] }
        end
        
        def self.has_positioning_constraints?(component)
          return false unless component.is_a?(Hash)
          
          # These are constraints that use margins in linkTo()
          # For alignXxxView, margins should be applied as padding modifiers
          # For alignTop/Bottom/Left/Right to parent, margins are applied in linkTo()
          positioning_attrs = [
            'alignTopOfView', 'alignBottomOfView', 'alignLeftOfView', 'alignRightOfView',
            'alignTopView', 'alignBottomView', 'alignLeftView', 'alignRightView',
            'alignCenterVerticalView', 'alignCenterHorizontalView',
            'alignTop', 'alignBottom', 'alignLeft', 'alignRight'
          ]
          
          # centerInParent, centerHorizontal, centerVertical don't use margins in linkTo()
          # so they should still apply margins as padding
          positioning_attrs.any? { |attr| component[attr] }
        end
        
        def self.should_apply_margins_as_padding?(component)
          return false unless component.is_a?(Hash)
          
          # Don't apply margins as padding if they're already handled in linkTo()
          # All positioning constraints now handle margins in linkTo()
          return !has_positioning_constraints?(component)
        end
        
        def self.generate_constraint_layout(json_data, children, depth, required_imports, parent_type = nil, is_root: false)
          code = indent("ConstraintLayout(", depth)

          # Build modifiers
          modifiers = []
          # id → testTag first, same contract as every other container.
          # This path used to drop it, which made every layout whose root
          # takes the ConstraintLayout branch (any child with align*View
          # relative positioning) unfindable by the test driver — the
          # conformance align* fixtures were uncapturable ("'root' not
          # found") until this line.
          # The stages of container_component, one for one (ticket
          # kjui-tools-constraintlayout-view-onclick-not-wired): this path had
          # no alignment, shadow or clickable — a View with relatively placed
          # children called no onClick, onLongPress, pan or pinch and drew no
          # shadow in generated code, while the dynamic face, which builds this
          # node with the standard order, did. The blocker is build_clickable's.
          modifiers.concat(Helpers::ModifierBuilder.build_alignment(json_data, required_imports, parent_type))
          modifiers.concat(Helpers::ModifierBuilder.build_margins(json_data))
          # weight is a Row's or a Column's (RowScope / ColumnScope), as on the container
          modifiers.concat(Helpers::ModifierBuilder.build_weight(json_data, parent_type)) if %w[Row Column].include?(parent_type)
          modifiers.concat(Helpers::ModifierBuilder.build_size(json_data, parent_type, required_imports))
          modifiers.concat(Helpers::ModifierBuilder.build_offset(json_data, required_imports))
          # testTag after margins and offset, before alpha: the tagged box (resource-id
          # bounds, TalkBack focus) is the drawn box. Ticket
          # kjui-a11y-bounds-of-a-margined-view-include-its-margin.
          modifiers.concat(Helpers::ModifierBuilder.build_test_tag(json_data, required_imports))
          # A View that moves when pressed (animate / animation) takes the
          # pressed order between the tag and the padding.
          press_motion = Helpers::ModifierBuilder.press_view_motion(json_data)
          if press_motion
            modifiers.concat(Helpers::ModifierBuilder.build_pressed_stages(json_data, press_motion, required_imports))
          else
            modifiers.concat(Helpers::ModifierBuilder.build_alpha(json_data, required_imports))
            modifiers.concat(Helpers::ModifierBuilder.build_shadow(json_data, required_imports))
            modifiers.concat(Helpers::ModifierBuilder.build_background(json_data, required_imports))
            modifiers.concat(Helpers::ModifierBuilder.build_clickable(json_data, required_imports))
          end
          modifiers.concat(Helpers::ModifierBuilder.build_padding(json_data))

          if modifiers.any? || is_root
            code += Helpers::ModifierBuilder.format(modifiers, depth, is_root: is_root)
          end
          code += "\n" + indent(") {", depth)

          # One createRef per child — constrainAs below references every
          # child, so every ref must exist (the old code declared refs only
          # for id/positioned children but constrained all of them).
          # A data-only child (`{"data": [...]}`) declares the screen's data
          # and draws nothing — it gets no ref (the dispatch skips it, and an
          # unused `val view_0 = createRef()` was one more line for the
          # section split to strand).
          hash_children = children.select { |c| c.is_a?(Hash) && !data_only_child?(c) }
          ref_names = hash_children.each_with_index.map { |child, index| child['id'] || "view_#{index}" }
          ref_names.each do |ref_name|
            code += "\n" + indent("val #{ref_name} = createRef()", depth + 1)
          end
          code += "\n" if hash_children.any?

          # Children go through the REAL component dispatch
          # (compose_builder.generate_component via handle_container_result)
          # and get `.constrainAs(ref)` injected afterwards — the old local
          # mini-generators emitted bare `Box() { // Content }` placeholders
          # that dropped size/background/nested children (parity family
          # constraintlayout-child-pipeline; same pattern the SafeAreaView
          # constraint path already uses).
          #
          # A child whose margins are consumed by linkTo() (relative
          # positioning) must not ALSO apply them as padding modifiers —
          # strip the margin keys from the dispatched copy, mirroring the
          # old should_apply_margins_as_padding? gate.
          prepared_children = hash_children.map do |child|
            if has_positioning_constraints?(child)
              child.reject { |k, _| MARGIN_KEYS.include?(k) }
            else
              child
            end
          end

          # The siblings whose margins are drawn as padding (not stripped):
          # a sibling aligned to one adds its margin to reach the drawn box
          # (ModifierBuilder.margin_padding_terms).
          # A child centred on an axis is drawn moved by its centre offset
          # (build_center_margin_offset), its ref box is not: that is added
          # too, for a positioned child as well.
          anchor_paddings = hash_children.each_with_index.each_with_object({}) do |(child, index), map|
            terms = if has_positioning_constraints?(child)
                      { top: [], bottom: [], start: [], end: [] }
                    else
                      Helpers::ModifierBuilder.margin_padding_terms(child)
                    end
            terms = Helpers::ModifierBuilder.with_center_margin_offset(terms, child)
            next if terms.values.all?(&:empty?)

            map[child['id'] || "view_#{index}"] = terms
          end

          {
            code: code,
            children: prepared_children,
            layout_type: 'ConstraintLayout',
            json_data: json_data,
            closing: "\n" + indent("}", depth),
            # The decorator receives the margin-STRIPPED dispatch copy, but
            # linkTo() must read the margins — resolve the ORIGINAL child by
            # index (order is preserved 1:1 with prepared_children).
            child_decorator: lambda do |_child, child_code, child_depth, index|
              inject_constrain_as(hash_children[index], child_code, child_depth, index, anchor_paddings,
                                  refs: ref_names, required_imports: required_imports)
            end
          }
        end

        # Margin spellings consumed by build_relative_positioning's linkTo()
        # offsets for positioned children.
        MARGIN_KEYS = %w[
          margins topMargin bottomMargin leftMargin rightMargin
          startMargin endMargin marginTop marginBottom marginLeft
          marginRight marginStart marginEnd
        ].freeze

        def self.data_only_child?(child)
          # The entries ComposeBuilder#generate_component skips (no type, no include).
          !child.key?('type') && !child.key?('include') &&
            (child.key?('data') || child.key?('shared_data') || child.key?('variables'))
        end

        def self.inject_constrain_as(child_data, component_code, depth, index, anchor_paddings = {}, refs: nil,
                                     required_imports: nil)
          ref_name = child_data['id'] || "view_#{index}"
          constraints = Helpers::ModifierBuilder.build_relative_positioning(child_data, anchor_paddings, refs: refs,
                                                                            margins_in_links: has_positioning_constraints?(child_data))
          constraint_content = constraints.any? ? constraints.map { |c| indent(c, depth + 2) }.join("\n") : ""
          block = "modifier = Modifier.constrainAs(#{ref_name}) {"
          block += "\n#{constraint_content}" unless constraint_content.empty?
          block += "\n" + indent("}", depth + 1)
          # A child centred on an axis is moved back to the centre by half
          # the difference of its margins on it (build_center_margin_offset).
          block += Helpers::ModifierBuilder.build_center_margin_offset(child_data, required_imports).join

          # A child with a visibility is drawn inside VisibilityWrapper
          # (VisibilityHelper). Its content lambda is a BoxScope, where the
          # ConstraintLayout scope's constrainAs cannot be called ("cannot be
          # called in this context with an implicit receiver"): every such
          # child failed to compile, whatever its constraint (ticket
          # kjui-align-to-view-in-visibility-wrapper-and-margin-sign). The
          # wrapper is a direct child of the ConstraintLayout — it is the
          # element constrained, and the wrapped component fills it.
          wrapped = wrap_constrain_as(component_code, block, depth)
          return wrapped if wrapped

          if component_code.include?("modifier = Modifier")
            # Chain constrainAs right after `Modifier`; the child's own
            # modifiers continue on the following lines. Block replacer —
            # the content may contain `$` (Kotlin templates).
            component_code.sub("modifier = Modifier") { block }
          else
            # Rare: a child that emitted no modifier argument at all (real
            # components with an id always emit at least the testTag chain).
            insert_pos = component_code.index("(") + 1
            component_code.dup.insert(insert_pos, "\n" + indent(block, 0) + ",")
          end
        end
        
        # *component_code* with *block* (`modifier = Modifier.constrainAs(...)
        # { ... }`) as the modifier of its outer VisibilityWrapper, or nil when
        # the code is not one. The header is the wrapper's argument list, up to
        # the `) {` that opens its content; a modifier the wrapper already has
        # continues after the constrainAs block.
        def self.wrap_constrain_as(component_code, block, depth)
          return nil unless component_code.lstrip.start_with?('VisibilityWrapper(')

          open_at = component_code.index('VisibilityWrapper(')
          header_end = component_code.index(/\n[ \t]*\) \{/, open_at)
          return nil unless header_end

          header = component_code[open_at...header_end]
          new_header =
            if header.include?('modifier = Modifier')
              header.sub('modifier = Modifier') { block }
            else
              "#{header}\n#{'    ' * (depth + 1)}#{block},"
            end
          component_code[0...open_at] + new_header + component_code[header_end..]
        end

        def self.quote(text)
          # Escape special characters properly
          escaped = text.gsub('\\', '\\\\\\\\')  # Escape backslashes first
                       .gsub('"', '\\"')           # Escape quotes
                       .gsub("\n", '\\n')           # Escape newlines
                       .gsub("\r", '\\r')           # Escape carriage returns
                       .gsub("\t", '\\t')           # Escape tabs
          "\"#{escaped}\""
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