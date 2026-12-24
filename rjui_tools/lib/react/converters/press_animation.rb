# frozen_string_literal: true

module RjuiTools
  module React
    module Converters
      # The press animation — `animate` / `animation` on a Button or an onClick
      # View (attribute_definitions.json; jsonui-cli docs/plans
      # 2026-12-24-button-press-animation-design.md §2.2, §2.4, §3.4 web).
      #
      # While pressed the node shrinks (CSS `scale`) and its background fades to
      # `opacity` of itself (over tapBackground when there is one). The touch
      # area does not shrink: an ::before grown by the shrink's inset carries
      # the click while the finger is down, so a press released at the node's
      # edge still clicks it (measured: without it Chromium and Firefox lose a
      # press 2px from the left or right edge). Reduce motion keeps the fade and
      # the colour and stops the shrink.
      #
      # A View shrinks only for a press on itself, not for one on a tappable
      # child: `:active` is held off while any descendant that is a control or
      # carries a tap (`.cursor-pointer` — every onClick View has it) is
      # active.
      #
      # Absent `animate` and `animation`, rjui.config.json decides —
      # `button.pressAnimate` / `view.pressAnimate`, both false unless the app
      # sets them — so a project that sets nothing generates exactly what it
      # did. Where either is written and the node cannot be tapped (enabled,
      # canTap or userInteractionEnabled false, or a binding while it is false)
      # it does not move.
      module PressAnimation
        PRESS_DEFAULTS = { 'scale' => 0.95, 'opacity' => 0.8, 'duration' => 100 }.freeze

        # The descendants whose press is their own, not the View's.
        PRESS_OWN_CHILD = ':is(button,a,input,select,textarea,[role=button],[tabindex],.cursor-pointer)'
        VIEW_PRESS_VARIANT = "[&:active:not(:has(#{PRESS_OWN_CHILD}:active))]".freeze

        # The names already warned about belong to one build: the table is kept in
        # the build's config (ReactGenerator puts it there; a converter made with a
        # config of its own starts one in it), never in the process, so a second
        # build in the same process (a spec, `rjui watch`) warns again.
        PRESS_UNREGISTERED_KEY = '_press_unregistered_named'

        # The press animation of this node: nil (none), { 'scale', 'opacity',
        # 'duration' } (the built-in shrink), or { 'class_name' } (a name the
        # app registered in rjui.config.json `pressAnimations`).
        def press_animation
          return @press_animation if defined?(@press_animation)

          @press_animation = resolve_press_animation
        end

        def press_animated?
          !press_animation.nil?
        end

        # Which kind's defaults apply: 'button', 'view', or nil (no press animation here).
        def press_kind
          return 'button' if json['type'] == 'Button'
          return 'view' if JsonUIShared::TypeSynonyms.drawn_type(json['type'] || 'View') == 'View' && click_attached?

          nil
        end

        def press_config(kind)
          value = config.is_a?(Hash) ? config[kind] : nil
          value.is_a?(Hash) ? value : {}
        end

        def resolve_press_animation
          kind = press_kind
          return nil unless kind

          animate = attributes['animate']
          animation = attributes['animation']
          return nil if animate == false
          return nil if animate.nil? && animation.nil? && press_config(kind)['pressAnimate'] != true
          return nil if press_gate_closed?

          written = animation.nil? ? press_config(kind)['pressAnimation'] : animation
          press_spec(written, kind, true)
        end

        # A written or configured animation as the shape press_animation returns.
        # `fall_back` is false while reading the kind's configured default, so a
        # default that names nothing it knows is the built-in shrink.
        def press_spec(spec, kind, fall_back)
          default = -> { fall_back ? press_spec(press_config(kind)['pressAnimation'], kind, false) : PRESS_DEFAULTS.dup }
          case spec
          when nil, 'scale'
            PRESS_DEFAULTS.dup
          when 'none'
            nil
          when Hash
            case spec['type']
            when 'none' then nil
            when 'scale'
              PRESS_DEFAULTS.merge(spec.slice('scale', 'opacity', 'duration').select { |_, v| v.is_a?(Numeric) })
            else default.call # the validator names an object without its type
            end
          when String
            return default.call if spec.strip.start_with?('@{') # not read; the validator says so

            registered = config.is_a?(Hash) && config['pressAnimations'].is_a?(Hash) ? config['pressAnimations'][spec] : nil
            class_name = registered.is_a?(Hash) ? registered['className'] : nil
            return { 'class_name' => class_name.to_s } if class_name.is_a?(String) && !class_name.strip.empty?

            warn_press_unregistered(spec)
            default.call
          else
            default.call
          end
        end

        def warn_press_unregistered(name)
          named = config.is_a?(Hash) ? (config[PRESS_UNREGISTERED_KEY] ||= {}) : {}
          return if named[name]

          named[name] = true
          Core::Logger.warn(
            "animation '#{name}' is not registered in rjui.config.json pressAnimations: " \
            'the node uses its default animation'
          )
        end

        # A literal false on any gate of the tap: the node is never pressed.
        def press_gate_closed?
          %w[enabled canTap userInteractionEnabled].any? { |key| attributes[key] == false }
        end

        # The bound gates of the tap, as JS conditions: the classes apply while all hold.
        def press_gate_conditions
          %w[enabled canTap userInteractionEnabled].filter_map do |key|
            value = attributes[key]
            next unless value.is_a?(String) && has_binding?(value)

            extract_binding_property(value)
          end
        end

        def press_variant
          press_kind == 'view' ? VIEW_PRESS_VARIANT : 'active'
        end

        # The pressed background class for the fade: tapBackground, else the
        # background, faded to `opacity`; nil when there is nothing to fade (no
        # background, a gradient) and no tap colour.
        def press_background_class(opacity)
          tap = attributes['tapBackground'] || (press_kind == 'button' ? attributes['highlightBackground'] : nil)
          source = tap || attributes['background']
          return nil if source.nil? || (tap.nil? && source.to_s.include?('gradient'))

          base = if tap && press_kind == 'view' && has_binding?(source) && press_fade_base(attributes['background'])
                   # A moving View whose bound tapBackground is nil fades its own
                   # background (as iOS and Android do), not none: the tap colour's
                   # variable falls back to the base's.
                   bound_state_color_class(source, custom_property: '--jui-tap-bg', prefix: 'bg')
                   'bg-[var(--jui-tap-bg,var(--jui-press-base))]'
                 elsif has_binding?(source)
                   bound_state_color_class(source, custom_property: tap ? '--jui-tap-bg' : '--jui-bg', prefix: 'bg')
                 else
                   TailwindMapper.map_color(source.to_s, 'bg')
                 end
          return nil if base.nil? || base.empty?

          percent = (opacity * 100).round
          return nil if tap.nil? && percent >= 100

          percent < 100 ? "#{base}/#{percent}" : base
        end

        # Whether the generated element is placed absolutely already (an overlay
        # child): it is a containing block for its ::before without `relative`,
        # and `relative` beside `absolute` would undo its placement.
        def press_positioned_already?
          json['_overlay'] && json['_overlay'] != 'stack'
        end

        # Whether the press draws the built-in shrink and fade (and so the
        # pressed colour with them). A name registered in pressAnimations is the
        # app's own classes: the node keeps its tapBackground and transition as
        # they are, and adds them.
        def press_draws_builtin?
          press_animated? && !press_animation['class_name']
        end

        # The classes of the press animation: { always:, gated:, ungated: } — `always`
        # stays on the element whatever its gates say (`relative`: placing the
        # element on and off with a bound gate would move its absolute
        # children), `gated` goes behind the bound gates. Computed once, early
        # (prepare_press_animation, while the element's classes are built), so a
        # bound tap colour's custom property reaches the style it is written in.
        def press_animation_parts
          return @press_animation_parts if defined?(@press_animation_parts)

          @press_animation_parts = build_press_animation_parts
        end
        alias prepare_press_animation press_animation_parts

        def build_press_animation_parts
          spec = press_animation
          return nil unless spec
          return { always: [], gated: [spec['class_name']], ungated: [] } if spec['class_name']

          v = press_variant
          scale = spec['scale'].to_f
          always = press_positioned_already? ? [] : ['relative']
          gated = ['transition-[color,background-color,scale]', "duration-[#{spec['duration'].to_i}ms]"]
          if (scale - 1.0).abs > 1e-9
            gated << "#{v}:scale-[#{format_press_number(scale)}]"
            gated << "motion-reduce:#{v}:scale-100"
          end
          if scale < 1.0
            inset = ((1.0 / scale - 1.0) / 2.0 * 100).round(2)
            # Only while pressed: Tailwind 4 gives ::before its content with any
            # `before:` class, so an unconditioned one would widen the node's
            # hit area at rest too. `isolate` keeps the ::before, behind the
            # content, inside the node — without a stacking context of its own
            # Chromium and Firefox paint a negative z-index below the parent's
            # background and hand the edge to the parent (measured).
            gated << "#{v}:isolate" << "#{v}:before:content-['']" << "#{v}:before:absolute" <<
              "#{v}:before:-z-10" << "#{v}:before:inset-[-#{format_press_number(inset)}%]"
          end
          background = press_background_class(spec['opacity'].to_f)
          gated << "#{v}:#{background}" if background
          { always: always, gated: gated, ungated: press_unanimated_colour_classes }
        end

        # The base background a moving View's bound tap colour falls back to, as
        # the `--jui-press-base` variable; nil (nothing set) for no background or a gradient.
        def press_fade_base(background)
          return nil if background.nil? || background.to_s.include?('gradient')

          dynamic_styles['--jui-press-base'] = color_style_expr(background)
        end

        # While a bound gate is false the node is drawn as one without the
        # animation: its tap colour and transition as ButtonConverter /
        # pressed_background_classes give them (a literal false never animates,
        # and keeps them the same way).
        def press_unanimated_colour_classes
          tap = attributes['tapBackground'] || (press_kind == 'button' ? attributes['highlightBackground'] : nil)
          classes = []
          if tap
            base = has_binding?(tap) ? "bg-[var(--jui-tap-bg)]" : TailwindMapper.map_color(tap.to_s, 'bg')
            classes << "active:#{base}" unless base.nil? || base.empty?
          end
          classes << 'transition-colors' if press_kind == 'button' || !classes.empty?
          classes
        end

        # The classes as one string, without the gate (inspection, specs).
        def press_animation_class_string
          parts = press_animation_parts
          parts && (parts[:always] + parts[:gated]).join(' ')
        end

        def format_press_number(number)
          rounded = number.round(4)
          rounded == rounded.to_i ? rounded.to_i.to_s : rounded.to_s
        end

        # The press animation on the root element of `jsx`: its classes, behind
        # the tap's bound gates when there are any.
        def apply_press_animation_class(jsx)
          parts = press_animation_parts
          return jsx unless parts

          gates = press_gate_conditions
          gated = parts[:gated].join(' ')
          gated = "${(#{gates.join(') && (')}) ? #{gated.inspect} : #{parts[:ungated].join(' ').inspect}}" unless gates.empty?
          expression = (parts[:always] + [gated]).reject(&:empty?).join(' ')
          return jsx if expression.empty?

          append_class_to_element(jsx, expression, 'animate')
        end
      end
    end
  end
end
