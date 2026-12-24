require_relative '../binding/binding_expression'
require_relative 'color_palette'

module SjuiTools
  module SwiftUI
    module Views
      module ColorHelper
        # Thread-local storage for data definitions during build
        def self.data_definitions
          Thread.current[:sjui_data_definitions] || {}
        end

        def self.data_definitions=(definitions)
          Thread.current[:sjui_data_definitions] = definitions
        end

        # Check if a property has a default value (non-optional)
        def self.has_default_value?(property_name)
          return false unless data_definitions[property_name]
          !data_definitions[property_name]['defaultValue'].nil?
        end

        def size_to_swiftui(size)
          return nil if size.nil?
          
          case size
          when 'matchParent'
            '.infinity'
          when 'wrapContent'
            nil  # SwiftUIのデフォルト動作
          when Integer, Float
            size.to_s
          when String
            if size.match?(/^\d+$/)
              size
            else
              # その他の文字列はそのまま返す（変数名など）
              size
            end
          else
            size.to_s
          end
        end

        # A bound colour ('@{path}' or '@{path ?? default}'), by what the data
        # section declares the path to be. Every colour slot that takes a
        # binding goes through here, so a property reads the same in each:
        # the fill, `background`, `borderColor` and a bound `fontColor` used
        # to split — only the fill looked at the declaration, the rest always
        # wrapped the value in `getColor(for:)`, and a `Color` property became
        # `Color?` coerced to `Any` (a compiler warning per site).
        #
        # `fallback` is the slot's colour when the value is nil: Color.clear
        # for a fill, Color.black for a border.
        def bound_swiftui_color(color_value, fallback: 'Color.clear')
          # Canonical expression parsing: '@{path ?? default}' — the path
          # (not the whole inner expression) keys the data definition lookup
          inner = color_value[2..-2]
          parsed = SwiftUI::Binding::BindingExpression.parse(inner)
          property_name = parsed.path
          data_def = ColorHelper.data_definitions[property_name]

          # String type: resolve the colour name at runtime (string '??'
          # defaults apply for optional properties).
          #
          # An UNDECLARED property takes the String route too. A colour
          # arrives from JSON as a string, so String is what an undeclared
          # property almost certainly is, and `data.x ?? Color.clear` only
          # compiles if a `Color?` property happens to exist. Guessing `Color`
          # was guessing the rarer case in the situation where the generator
          # knows least.
          if data_def.nil? || data_def['class'].to_s == 'String'
            color_expr = SwiftUI::Binding::BindingExpression.swift_value_expr(inner)
            # fallback nil: the Color? itself (a moving View's pressed colour,
            # where nil means "the base background, faded").
            return "SwiftJsonUIConfiguration.shared.getColor(for: #{color_expr})#{fallback ? " ?? #{fallback}" : ''}"
          end

          # Color type: use directly (inline defaults are string literals —
          # not typeable as Color — so only the path is emitted).
          if ColorHelper.has_default_value?(property_name)
            "data.#{property_name}"
          else
            fallback ? "data.#{property_name} ?? #{fallback}" : "data.#{property_name}"
          end
        end

        def get_swiftui_color(color_value)
          return "Color.clear" if color_value.nil? || color_value.empty?

          # Check if it's a binding expression
          if color_value.is_a?(String) && color_value.start_with?('@{') && color_value.end_with?('}')
            return bound_swiftui_color(color_value)
          end

          # SwiftJsonUIConfiguration.shared.getColor(for:) を使用して色を取得
          # これにより、colorProviderが設定されていればそれを使用し、
          # そうでなければhex変換にフォールバックする
          #
          # The fallback is only reachable when getColor returns nil, and for
          # a name in colors.json it never does — so `Color.black` there is a
          # dead branch and rewriting it would churn every generated file on
          # a healthy project (measured on a consumer: 1307 sites, 102 files,
          # none of them a defect). Only the undefined name gets the new
          # fallback, and it gets the warning in the same breath.
          if ColorPalette.undefined?(color_value)
            ColorPalette.warn_once(color_value)
            return "SwiftJsonUIConfiguration.shared.getColor(for: \"#{color_value}\") ?? Color.clear"
          end

          "SwiftJsonUIConfiguration.shared.getColor(for: \"#{color_value}\") ?? Color.black"
        end
        
        def gradient_direction_to_swiftui(direction)
          # directionプロパティをSwiftUIのグラデーション方向に変換
          case direction
          when 'vertical', 'top_bottom'
            'startPoint: .top, endPoint: .bottom'
          when 'horizontal', 'left_right'
            'startPoint: .leading, endPoint: .trailing'
          when 'bottom_top'
            'startPoint: .bottom, endPoint: .top'
          when 'right_left'
            'startPoint: .trailing, endPoint: .leading'
          when 'topLeft_bottomRight', 'diagonal'
            'startPoint: .topLeading, endPoint: .bottomTrailing'
          when 'topRight_bottomLeft'
            'startPoint: .topTrailing, endPoint: .bottomLeading'
          when 'bottomLeft_topRight'
            'startPoint: .bottomLeading, endPoint: .topTrailing'
          when 'bottomRight_topLeft'
            'startPoint: .bottomTrailing, endPoint: .topLeading'
          else
            'startPoint: .top, endPoint: .bottom'  # デフォルト
          end
        end
      end
    end
  end
end