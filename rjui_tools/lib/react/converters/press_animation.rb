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

        @@press_unregistered_named = {}

        def self.reset_unregistered_named!
          @@press_unregistered_named = {}
        end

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
          return if @@press_unregistered_named[name]

          @@press_unregistered_named[name] = true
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

          base = if has_binding?(source)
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

        # The classes of the press animation (one string), without the gate.
        def press_animation_class_string
          spec = press_animation
          return nil unless spec
          return spec['class_name'] if spec['class_name']

          v = press_variant
          scale = spec['scale'].to_f
          classes = []
          classes << 'relative' unless press_positioned_already?
          classes << 'transition-[color,background-color,scale]'
          classes << "duration-[#{spec['duration'].to_i}ms]"
          if (scale - 1.0).abs > 1e-9
            classes << "#{v}:scale-[#{format_press_number(scale)}]"
            classes << "motion-reduce:#{v}:scale-100"
          end
          if scale < 1.0
            inset = ((1.0 / scale - 1.0) / 2.0 * 100).round(2)
            # Behind the content (it would paint over the children, being positioned) and still the node's
            # own hit area outside it: measured so in Chromium, WebKit and Firefox.
            classes << "#{v}:before:content-['']" << 'before:absolute' << 'before:-z-10' << "before:inset-[-#{format_press_number(inset)}%]"
          end
          background = press_background_class(spec['opacity'].to_f)
          classes << "#{v}:#{background}" if background
          classes.join(' ')
        end

        def format_press_number(number)
          rounded = number.round(4)
          rounded == rounded.to_i ? rounded.to_i.to_s : rounded.to_s
        end

        # The press animation on the root element of `jsx`: its classes, behind
        # the tap's bound gates when there are any.
        def apply_press_animation_class(jsx)
          classes = press_animation_class_string
          return jsx if classes.nil? || classes.empty?

          gates = press_gate_conditions
          expression = if gates.empty?
                         classes
                       else
                         "${(#{gates.join(') && (')}) ? #{classes.inspect} : \"\"}"
                       end
          append_class_to_element(jsx, expression, 'animate')
        end
      end
    end
  end
end
