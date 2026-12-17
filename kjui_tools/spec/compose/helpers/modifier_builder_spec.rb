# frozen_string_literal: true

require 'compose/helpers/modifier_builder'
require 'compose/helpers/import_manager'
require 'compose/helpers/resource_resolver'
require 'set'
require_relative '../../support/kotlin_compiler'

RSpec.describe KjuiTools::Compose::Helpers::ModifierBuilder do
  describe '.build_padding' do
    it 'builds single value padding' do
      json_data = { 'padding' => 16 }
      result = described_class.build_padding(json_data)
      expect(result).to include('.padding(16.dp)')
    end

    # RTL-aware canonical spellings (paddingStart/paddingEnd) — previously
    # dropped entirely by the codegen path while the dynamic reader applied
    # them. Parity family: common/paddingEnd__static (d=15).
    it 'builds paddingStart as start padding' do
      json_data = { 'paddingStart' => 8 }
      result = described_class.build_padding(json_data)
      expect(result).to include('.padding(start = 8.dp)')
    end

    it 'builds paddingEnd as end padding' do
      json_data = { 'paddingEnd' => 8 }
      result = described_class.build_padding(json_data)
      expect(result).to include('.padding(end = 8.dp)')
    end

    it 'builds array padding with 4 values' do
      json_data = { 'padding' => [10, 20, 30, 40] }
      result = described_class.build_padding(json_data)
      expect(result.first).to include('top = 10.dp')
      expect(result.first).to include('end = 20.dp')
      expect(result.first).to include('bottom = 30.dp')
      expect(result.first).to include('start = 40.dp')
    end

    it 'builds individual padding attributes' do
      json_data = { 'paddingTop' => 10, 'paddingBottom' => 20 }
      result = described_class.build_padding(json_data)
      expect(result).to include('.padding(top = 10.dp)')
      expect(result).to include('.padding(bottom = 20.dp)')
    end

    it 'handles paddings attribute' do
      json_data = { 'paddings' => 16 }
      result = described_class.build_padding(json_data)
      expect(result).to include('.padding(16.dp)')
    end
  end

  describe '.build_margins' do
    it 'builds single value margins' do
      json_data = { 'margins' => 8 }
      result = described_class.build_margins(json_data)
      expect(result).to include('.padding(8.dp)')
    end

    it 'builds array margins with 4 values' do
      json_data = { 'margins' => [5, 10, 15, 20] }
      result = described_class.build_margins(json_data)
      expect(result.first).to include('top = 5.dp')
    end

    it 'builds individual margin attributes' do
      json_data = { 'topMargin' => 10, 'leftMargin' => 20 }
      result = described_class.build_margins(json_data)
      expect(result).to include('.padding(top = 10.dp)')
      expect(result).to include('.padding(start = 20.dp)')
    end
  end

  describe '.build_weight' do
    it 'builds weight modifier when in Row/Column' do
      json_data = { 'weight' => 1 }
      result = described_class.build_weight(json_data, 'Row')
      expect(result).to include('.weight(1f)')
    end

    it 'returns empty when weight is 0' do
      json_data = { 'weight' => 0 }
      result = described_class.build_weight(json_data, 'Row')
      expect(result).to be_empty
    end

    it 'returns empty when no parent orientation' do
      json_data = { 'weight' => 1 }
      result = described_class.build_weight(json_data, nil)
      expect(result).to be_empty
    end
  end

  describe '.build_size' do
    it 'builds width modifier' do
      json_data = { 'width' => 100 }
      result = described_class.build_size(json_data)
      expect(result).to include('.requiredWidth(100.dp)')
    end

    it 'builds height modifier' do
      json_data = { 'height' => 50 }
      result = described_class.build_size(json_data)
      expect(result).to include('.requiredHeight(50.dp)')
    end

    it 'builds fillMaxWidth for matchParent' do
      json_data = { 'width' => 'matchParent' }
      result = described_class.build_size(json_data)
      expect(result).to include('.fillMaxWidth()')
    end

    it 'builds fillMaxHeight for matchParent' do
      json_data = { 'height' => 'matchParent' }
      result = described_class.build_size(json_data)
      expect(result).to include('.fillMaxHeight()')
    end

    it 'builds wrapContentWidth for wrapContent' do
      json_data = { 'width' => 'wrapContent' }
      result = described_class.build_size(json_data)
      expect(result).to include('.wrapContentWidth()')
    end

    it 'builds min/max width constraints' do
      json_data = { 'minWidth' => 50, 'maxWidth' => 200 }
      result = described_class.build_size(json_data)
      expect(result).to include('.widthIn(min = 50.dp, max = 200.dp)')
    end

    # Regression: kjui-responsive-widthin-after-fillmaxwidth-no-op.
    # `.fillMaxWidth()` pins min = max = parent's maxWidth. A trailing
    # `.widthIn(max = N.dp)` then can't narrow maxWidth because minWidth
    # is already pinned to parent's width — the constraint clamps back to
    # 940dp on a tablet chat pane and the bordered button overflows.
    # Order must be: widthIn (cap) FIRST, then fillMaxWidth (fill within
    # the cap). Same applies to heightIn / fillMaxHeight.
    it 'emits widthIn(max=...) before fillMaxWidth when both width:matchParent and maxWidth are present' do
      json_data = { 'width' => 'matchParent', 'maxWidth' => 320 }
      result = described_class.build_size(json_data)
      width_in_idx = result.index('.widthIn(max = 320.dp)')
      fill_idx = result.index('.fillMaxWidth()')
      expect(width_in_idx).not_to be_nil
      expect(fill_idx).not_to be_nil
      expect(width_in_idx).to be < fill_idx
    end

    it 'emits combined widthIn(min,max) before fillMaxWidth' do
      json_data = { 'width' => 'matchParent', 'minWidth' => 100, 'maxWidth' => 320 }
      result = described_class.build_size(json_data)
      width_in_idx = result.index('.widthIn(min = 100.dp, max = 320.dp)')
      fill_idx = result.index('.fillMaxWidth()')
      expect(width_in_idx).not_to be_nil
      expect(fill_idx).not_to be_nil
      expect(width_in_idx).to be < fill_idx
    end

    # WRAP is the opposite of FILL, and the comment used to cover both with
    # one sentence. `.wrapContentWidth()` measures its content ignoring the
    # incoming minimum, so a preceding `.widthIn(min = N)` is exactly the
    # constraint it discards — the node came out at its content's width
    # (40dp) where dynamic and web both render the 150dp floor. The bound
    # goes AFTER the wrap, which is also where the dynamic chain puts it
    # (plan 49 lane C, G's 3-column measurement).
    it 'emits widthIn(min=...) AFTER wrapContentWidth' do
      json_data = { 'width' => 'wrapContent', 'minWidth' => 150 }
      result = described_class.build_size(json_data)
      expect(result.index('.wrapContentWidth()')).to be < result.index('.widthIn(min = 150.dp)')
    end

    it 'emits heightIn(min=...) AFTER wrapContentHeight' do
      json_data = { 'height' => 'wrapContent', 'minHeight' => 150 }
      result = described_class.build_size(json_data)
      expect(result.index('.wrapContentHeight()')).to be < result.index('.heightIn(min = 150.dp)')
    end

    it 'puts a wrap max bound after the wrap too, matching the dynamic chain' do
      json_data = { 'width' => 'wrapContent', 'maxWidth' => 150 }
      result = described_class.build_size(json_data)
      expect(result).to eq(['.wrapContentWidth()', '.widthIn(max = 150.dp)'])
    end

    # An EXPLICIT numeric size is the opposite case: the declared dimension
    # wins over the min/max bounds — the dynamic chain `.width(N).widthIn(...)`
    # pins the constraints first, leaving the bound inert, and all render
    # paths agree (ios reference renders the declared width). Emitting the
    # bound first would clamp the declared size instead.
    # Parity family: common/maxWidth__static (codegen clamped 200 -> 150, d=51).
    it 'emits width(N) before widthIn(max=...) when the width is explicit' do
      json_data = { 'width' => 200, 'maxWidth' => 150 }
      result = described_class.build_size(json_data)
      width_idx = result.index('.requiredWidth(200.dp)')
      width_in_idx = result.index('.widthIn(max = 150.dp)')
      expect(width_idx).not_to be_nil
      expect(width_in_idx).not_to be_nil
      expect(width_idx).to be < width_in_idx
    end

    it 'emits height(N) before heightIn(max=...) when the height is explicit' do
      json_data = { 'height' => 200, 'maxHeight' => 150 }
      result = described_class.build_size(json_data)
      height_idx = result.index('.requiredHeight(200.dp)')
      height_in_idx = result.index('.heightIn(max = 150.dp)')
      expect(height_idx).not_to be_nil
      expect(height_in_idx).not_to be_nil
      expect(height_idx).to be < height_in_idx
    end

    it 'emits heightIn(max=...) before fillMaxHeight when both height:matchParent and maxHeight are present' do
      json_data = { 'height' => 'matchParent', 'maxHeight' => 240 }
      result = described_class.build_size(json_data)
      height_in_idx = result.index('.heightIn(max = 240.dp)')
      fill_idx = result.index('.fillMaxHeight()')
      expect(height_in_idx).not_to be_nil
      expect(fill_idx).not_to be_nil
      expect(height_in_idx).to be < fill_idx
    end

    it 'builds aspect ratio' do
      json_data = { 'aspectWidth' => 16, 'aspectHeight' => 9 }
      result = described_class.build_size(json_data)
      ratio = 16.0 / 9.0
      expect(result).to include(".aspectRatio(#{ratio}f)")
    end

    # A Label's text in a frame taller than it sits by its gravity's vertical
    # part — top, bottom, the middle for center / centerVertical — and in the
    # middle when the gravity names none (the orchestrator's ruling 2026-09-27, round 17;
    # gravityDefaults -> leafOwnFrameChannel), as iOS places it. The Label's
    # own chain appends it inside its background and padding
    # (label_vertical_alignment); build_size no longer pairs it with the
    # height, which drew a minHeight Label's background only as tall as its
    # text, and never paired a numeric height (the text sat at the top).
    # Regression before it: kjui-label-gravity-center-not-vertically-centered.
    context 'Label vertical placement (label_vertical_alignment)' do
      def valign(json, parent = nil)
        described_class.label_vertical_alignment({ 'type' => 'Label' }.merge(json), parent)
      end

      it 'places the text by the gravity in a frame of its own: numeric, matchParent, minHeight, a vertical weight' do
        expect(valign({ 'height' => 56, 'gravity' => 'center' })).to eq('.wrapContentHeight(align = Alignment.CenterVertically)')
        expect(valign({ 'height' => 'matchParent', 'gravity' => 'center' })).to eq('.wrapContentHeight(align = Alignment.CenterVertically)')
        expect(valign({ 'minHeight' => 36, 'gravity' => 'centerVertical' })).to eq('.wrapContentHeight(align = Alignment.CenterVertically)')
        expect(valign({ 'weight' => 1, 'gravity' => 'center' }, 'Column')).to eq('.wrapContentHeight(align = Alignment.CenterVertically)')
        expect(valign({ 'height' => 56, 'gravity' => 'bottom' })).to eq('.wrapContentHeight(align = Alignment.Bottom)')
        expect(valign({ 'height' => 56, 'gravity' => %w[top centerHorizontal] })).to be_nil
      end

      it 'puts it in the middle when the gravity names no vertical place, or none at all' do
        expect(valign({ 'height' => 56 })).to eq('.wrapContentHeight(align = Alignment.CenterVertically)')
        expect(valign({ 'height' => 'matchParent', 'gravity' => 'left' })).to eq('.wrapContentHeight(align = Alignment.CenterVertically)')
      end

      it 'does nothing where the frame is the text: wrapContent, undeclared, a weight along a row' do
        expect(valign({ 'height' => 'wrapContent', 'gravity' => 'center' })).to be_nil
        expect(valign({ 'gravity' => 'center' })).to be_nil
        expect(valign({ 'weight' => 1, 'gravity' => 'center' }, 'Row')).to be_nil
      end

      it 'leaves build_size to the frame: a minHeight is heightIn, and no wrapContentHeight(align) is paired there' do
        result = described_class.build_size({ 'type' => 'Label', 'minHeight' => 44, 'height' => 'wrapContent', 'gravity' => 'center' })
        expect(result).to include('.heightIn(min = 44.dp)')
        expect(result.join).not_to include('defaultMinSize')
        expect(result.join).not_to include('wrapContentHeight(align')
        expect(described_class.build_size({ 'type' => 'View', 'height' => 'matchParent', 'gravity' => 'center' }).join).not_to include('wrapContentHeight(align')
      end
    end
  end

  describe '.build_shadow' do
    let(:imports) { Set.new }

    it 'parses the five-field UIKit pipe contract' do
      json_data = { 'shadow' => '#000000|2|2|0.5|4' }
      result = described_class.build_shadow(json_data, imports)
      expect(result.first).to include('.dropShadow(')
      expect(result.first).to include('radius = 4.0.dp')
      expect(result.first).to include('offset = DpOffset(2.0.dp, 2.0.dp)')
      expect(result.first).to include('alpha = 0.5f')
      expect(imports).to include(:dp_offset)
    end

    it 'draws nothing for a malformed string — anything but five fields is invalid' do
      json_data = { 'shadow' => '#000000' }
      result = described_class.build_shadow(json_data, imports)
      expect(result).to be_empty
    end

    it 'builds complex shadow with radius' do
      json_data = { 'shadow' => { 'radius' => 8 }, 'cornerRadius' => 12 }
      result = described_class.build_shadow(json_data, imports)
      expect(result.first).to include('radius = 8.dp')
      expect(result.first).to include('RoundedCornerShape(12.dp)')
    end

    it 'adds drop_shadow import' do
      json_data = { 'shadow' => '#000000|2|2|0.5|4' }
      described_class.build_shadow(json_data, imports)
      expect(imports).to include(:drop_shadow)
    end
  end

  describe '.build_background' do
    let(:imports) { Set.new }

    it 'builds simple background' do
      json_data = { 'background' => '#FF0000' }
      result = described_class.build_background(json_data, imports)
      # ResourceResolver.process_color returns parseColor format
      expect(result.first).to include('.background(')
      expect(result.first).to include('#FF0000')
    end

    it 'builds background with corner radius' do
      json_data = { 'background' => '#FF0000', 'cornerRadius' => 8 }
      result = described_class.build_background(json_data, imports)
      expect(result).to include('.clip(RoundedCornerShape(8.dp))')
      expect(result.join).to include('.background(')
    end

    it 'builds border without background' do
      json_data = { 'borderColor' => '#0000FF', 'borderWidth' => 2, 'cornerRadius' => 4 }
      result = described_class.build_background(json_data, imports)
      expect(result.join).to include('.border(2.dp,')
      expect(result.join).to include('RoundedCornerShape(4.dp)')
    end

    # Regression: kjui-border-without-corner-radius-missing-rectangle-shape-import.
    # `RectangleShape` lives in `androidx.compose.ui.graphics`, NOT in the
    # `androidx.compose.foundation.shape` namespace registered by `:shape`.
    # Border emit without `cornerRadius` referenced `RectangleShape` but
    # never asked for its import, blowing up Kotlin compile with
    # "Unresolved reference 'RectangleShape'".
    it 'registers :rectangle_shape import when border has no cornerRadius' do
      json_data = { 'borderColor' => '#0000FF', 'borderWidth' => 1 }
      described_class.build_background(json_data, imports)
      expect(imports).to include(:rectangle_shape)
    end

    it 'does NOT register :rectangle_shape when cornerRadius is present' do
      json_data = { 'borderColor' => '#0000FF', 'borderWidth' => 1, 'cornerRadius' => 4 }
      described_class.build_background(json_data, imports)
      expect(imports).not_to include(:rectangle_shape)
    end

    it 'emits .border(...) with RectangleShape literal when no cornerRadius' do
      json_data = { 'borderColor' => '#0000FF', 'borderWidth' => 1 }
      result = described_class.build_background(json_data, imports)
      expect(result.join).to include('RectangleShape')
      expect(result.join).not_to include('RoundedCornerShape')
    end
  end

  describe '.build_shadow (RectangleShape import — regression)' do
    let(:imports) { Set.new }

    it 'registers :rectangle_shape when shadow has no cornerRadius (string form)' do
      json_data = { 'shadow' => '#000000|2|2|0.5|4' }
      described_class.build_shadow(json_data, imports)
      expect(imports).to include(:rectangle_shape)
    end

    it 'registers :rectangle_shape when shadow has no cornerRadius (hash form)' do
      json_data = { 'shadow' => { 'radius' => 6 } }
      described_class.build_shadow(json_data, imports)
      expect(imports).to include(:rectangle_shape)
    end

    it 'does NOT register :rectangle_shape when cornerRadius is present' do
      json_data = { 'shadow' => { 'radius' => 6 }, 'cornerRadius' => 8 }
      described_class.build_shadow(json_data, imports)
      expect(imports).not_to include(:rectangle_shape)
    end
  end

  describe '.build_visibility' do
    let(:imports) { Set.new }

    it 'handles static visibility' do
      json_data = { 'visibility' => 'gone' }
      result = described_class.build_visibility(json_data, imports)
      expect(result[:visibility_info][:visibility]).to eq('gone')
    end

    it 'handles data binding visibility' do
      json_data = { 'visibility' => '@{isVisible}' }
      result = described_class.build_visibility(json_data, imports)
      expect(result[:visibility_info][:visibility_binding]).to eq('data.isVisible')
    end

    it 'handles hidden attribute' do
      json_data = { 'hidden' => true }
      result = described_class.build_visibility(json_data, imports)
      expect(result[:visibility_info][:hidden]).to be true
    end

    it 'handles hidden data binding' do
      json_data = { 'hidden' => '@{isHidden}' }
      result = described_class.build_visibility(json_data, imports)
      expect(result[:visibility_info][:hidden_binding]).to eq('data.isHidden')
    end

    # Canonical negation emit (binding_semantics.json): hidden is a boolean
    # value context, so '@{!prop}' must produce valid Kotlin. The old emit
    # produced 'data.!isLogin' (compile error); a bare nullable boolean is
    # coerced so the '!' operator always has a non-null receiver.
    it 'emits a real Kotlin negation for hidden negation bindings' do
      json_data = { 'hidden' => '@{!isLogin}' }
      result = described_class.build_visibility(json_data, imports)
      expect(result[:visibility_info][:hidden_binding]).to eq('!(data.isLogin ?: false)')
    end

    it 'emits an elvis default for hidden ?? bindings' do
      json_data = { 'hidden' => '@{isHidden ?? false}' }
      result = described_class.build_visibility(json_data, imports)
      expect(result[:visibility_info][:hidden_binding]).to eq('(data.isHidden ?: false)')
    end

    it 'emits an elvis default for visibility ?? bindings' do
      json_data = { 'visibility' => "@{paneVisibility ?? 'gone'}" }
      result = described_class.build_visibility(json_data, imports)
      expect(result[:visibility_info][:visibility_binding]).to eq('(data.paneVisibility ?: "gone")')
    end

    it 'builds alpha modifier' do
      json_data = { 'alpha' => 0.5 }
      result = described_class.build_visibility(json_data, imports)
      expect(result[:modifiers]).to include('.alpha(0.5f)')
    end

    it 'handles opacity as alpha' do
      json_data = { 'opacity' => 0.8 }
      result = described_class.build_visibility(json_data, imports)
      expect(result[:modifiers]).to include('.alpha(0.8f)')
    end
  end

  describe '.build_alignment' do
    let(:imports) { Set.new }

    context 'in Row' do
      it 'builds vertical alignment' do
        json_data = { 'alignTop' => true }
        result = described_class.build_alignment(json_data, imports, 'Row')
        expect(result).to include('.align(Alignment.Top)')
      end

      it 'builds center vertical' do
        json_data = { 'centerVertical' => true }
        result = described_class.build_alignment(json_data, imports, 'Row')
        expect(result).to include('.align(Alignment.CenterVertically)')
      end
    end

    context 'in Column' do
      it 'builds horizontal alignment' do
        json_data = { 'alignLeft' => true }
        result = described_class.build_alignment(json_data, imports, 'Column')
        expect(result).to include('.align(Alignment.Start)')
      end

      it 'builds center horizontal' do
        json_data = { 'centerHorizontal' => true }
        result = described_class.build_alignment(json_data, imports, 'Column')
        expect(result).to include('.align(Alignment.CenterHorizontally)')
      end
    end

    context 'in Box' do
      it 'builds top-left alignment' do
        json_data = { 'alignTop' => true, 'alignLeft' => true }
        result = described_class.build_alignment(json_data, imports, 'Box')
        expect(result).to include('.align(Alignment.TopStart)')
      end

      it 'builds center alignment' do
        json_data = { 'centerInParent' => true }
        result = described_class.build_alignment(json_data, imports, 'Box')
        expect(result).to include('.align(Alignment.Center)')
      end

      it 'builds bottom-right alignment' do
        json_data = { 'alignBottom' => true, 'alignRight' => true }
        result = described_class.build_alignment(json_data, imports, 'Box')
        expect(result).to include('.align(Alignment.BottomEnd)')
      end

      it 'uses BiasAlignment for centered horizontal with top' do
        json_data = { 'alignTop' => true, 'centerHorizontal' => true }
        result = described_class.build_alignment(json_data, imports, 'Box')
        expect(result.first).to include('BiasAlignment(0f, -1f)')
      end
    end
  end

  describe '.build_relative_positioning' do
    it 'builds constraints for alignTopOfView' do
      json_data = { 'alignTopOfView' => 'other' }
      result = described_class.build_relative_positioning(json_data)
      expect(result).to include('bottom.linkTo(other.top)')
    end

    it 'builds constraints with margins' do
      json_data = { 'alignTopOfView' => 'other', 'bottomMargin' => 8 }
      result = described_class.build_relative_positioning(json_data)
      expect(result).to include('bottom.linkTo(other.top, margin = 8.dp)')
    end

    it 'builds parent constraints' do
      json_data = { 'alignTop' => true, 'alignLeft' => true }
      result = described_class.build_relative_positioning(json_data)
      expect(result).to include('top.linkTo(parent.top)')
      expect(result).to include('start.linkTo(parent.start)')
    end

    it 'builds center constraints' do
      json_data = { 'centerInParent' => true }
      result = described_class.build_relative_positioning(json_data)
      expect(result).to include('top.linkTo(parent.top)')
      expect(result).to include('bottom.linkTo(parent.bottom)')
      expect(result).to include('start.linkTo(parent.start)')
      expect(result).to include('end.linkTo(parent.end)')
    end
  end

  describe '.format' do
    it 'formats single modifier' do
      modifiers = ['.padding(16.dp)']
      result = described_class.format(modifiers, 0)
      expect(result).to include('modifier = Modifier')
      expect(result).to include('.padding(16.dp)')
    end

    it 'formats multiple modifiers' do
      modifiers = ['.width(100.dp)', '.height(50.dp)']
      result = described_class.format(modifiers, 0)
      expect(result).to include('.width(100.dp)')
      expect(result).to include('.height(50.dp)')
    end

    it 'returns empty string for empty modifiers' do
      result = described_class.format([], 0)
      expect(result).to eq('')
    end

    context 'with is_root: true (caller modifier propagation)' do
      it 'starts the chain from lowercase `modifier`' do
        modifiers = ['.padding(16.dp)']
        result = described_class.format(modifiers, 0, is_root: true)
        expect(result).to include('modifier = modifier')
        expect(result).not_to include('modifier = Modifier')
        expect(result).to include('.padding(16.dp)')
      end

      it 'emits a standalone `modifier = modifier` for an empty chain' do
        result = described_class.format([], 0, is_root: true)
        expect(result).to include('modifier = modifier')
        # No fresh `Modifier` starting point should appear.
        expect(result).not_to include('modifier = Modifier')
      end

      it 'works when modifiers start with the literal "Modifier" sentinel' do
        # Some callers prepend "Modifier" as a sentinel — the chain still
        # opens from caller's `modifier` when is_root.
        modifiers = ['Modifier', '.fillMaxSize()']
        result = described_class.format(modifiers, 0, is_root: true)
        expect(result).to include('modifier = modifier')
        expect(result).to include('.fillMaxSize()')
      end
    end

    context 'with is_root: false (default, nested)' do
      it 'starts the chain from uppercase `Modifier` (regression guard)' do
        modifiers = ['.padding(16.dp)']
        result = described_class.format(modifiers, 0)
        expect(result).to include('modifier = Modifier')
        expect(result).not_to match(/modifier = modifier\b/)
      end

      it 'returns "" for an empty chain when not root (regression guard)' do
        result = described_class.format([], 0)
        expect(result).to eq('')
      end
    end
  end

  describe '.process_dimension' do
    it 'returns dp for numeric value' do
      result = described_class.send(:process_dimension, 16)
      expect(result).to eq('16.dp')
    end

    it 'returns dp for float value' do
      result = described_class.send(:process_dimension, 8.5)
      expect(result).to eq('8.5.dp')
    end

    # These two used to pin `data.paddingValue.dp`. A property with no
    # data-section defaultValue is generated `var x: T? = null`, so that emit
    # dereferences a nullable and the build dies on it (plan 49 lane C). The
    # canonical emit coalesces; `?.dp ?: N.dp` rather than `(x ?: N).dp`
    # because `Double? ?: Int` widens to a type `.dp` does not resolve on.
    it 'handles data binding syntax' do
      result = described_class.send(:process_dimension, '@{paddingValue}')
      expect(result).to eq('(data.paddingValue?.dp ?: 0.dp)')
    end

    it 'handles data binding with complex variable name' do
      result = described_class.send(:process_dimension, '@{item.padding}')
      expect(result).to eq('(data.item.padding?.dp ?: 0.dp)')
    end

    it 'evaluates an authored ?? default instead of passing it through' do
      # The old hand-rolled branch took `$1` verbatim, so this emitted
      # `data.gap ?? 10.dp` — `??` is not Kotlin.
      result = described_class.send(:process_dimension, '@{gap ?? 10}')
      expect(result).to eq('(data.gap?.dp ?: 10.dp)')
    end

    it 'dereferences directly when the data section gives the property a default' do
      KjuiTools::Compose::Helpers::ResourceResolver.data_definitions = {
        'gap' => { 'name' => 'gap', 'class' => 'Int', 'defaultValue' => '0' }
      }
      result = described_class.send(:process_dimension, '@{gap}')
      expect(result).to eq('data.gap.dp')
    ensure
      KjuiTools::Compose::Helpers::ResourceResolver.data_definitions = {}
    end

    it 'returns dp for regular string value' do
      result = described_class.send(:process_dimension, '24')
      expect(result).to eq('24.dp')
    end

    it 'returns 0.dp for nil or unsupported types' do
      result = described_class.send(:process_dimension, nil)
      expect(result).to eq('0.dp')
    end
  end

  describe '.has_lifecycle_events?' do
    it 'returns truthy when onAppear is present' do
      json_data = { 'onAppear' => 'loadData' }
      expect(described_class.has_lifecycle_events?(json_data)).to be_truthy
    end

    it 'returns truthy when onDisappear is present' do
      json_data = { 'onDisappear' => 'cleanup' }
      expect(described_class.has_lifecycle_events?(json_data)).to be_truthy
    end

    it 'returns truthy when both are present' do
      json_data = { 'onAppear' => 'loadData', 'onDisappear' => 'cleanup' }
      expect(described_class.has_lifecycle_events?(json_data)).to be_truthy
    end

    it 'returns falsy when neither is present' do
      json_data = { 'type' => 'View' }
      expect(described_class.has_lifecycle_events?(json_data)).to be_falsy
    end
  end

  describe '.build_lifecycle_effects' do
    let(:imports) { Set.new }

    context 'with onAppear' do
      it 'generates LaunchedEffect code' do
        json_data = { 'onAppear' => 'loadData' }
        result = described_class.build_lifecycle_effects(json_data, 1, imports)
        expect(result[:before]).to include('LaunchedEffect(Unit)')
        expect(result[:before]).to include('data.loadData?.invoke()')
      end

      it 'handles handler with colon' do
        json_data = { 'onAppear' => 'loadData:' }
        result = described_class.build_lifecycle_effects(json_data, 1, imports)
        expect(result[:before]).to include('data.loadData?.invoke()')
      end

      it 'strips @{} binding syntax' do
        json_data = { 'onAppear' => '@{onInitComplete}' }
        result = described_class.build_lifecycle_effects(json_data, 1, imports)
        expect(result[:before]).to include('data.onInitComplete?.invoke()')
        expect(result[:before]).not_to include('@{')
      end

      it 'adds launched_effect import' do
        json_data = { 'onAppear' => 'loadData' }
        described_class.build_lifecycle_effects(json_data, 1, imports)
        expect(imports).to include(:launched_effect)
      end

      it 'includes onAppear comment' do
        json_data = { 'onAppear' => 'loadData' }
        result = described_class.build_lifecycle_effects(json_data, 1, imports)
        expect(result[:before]).to include('// onAppear lifecycle event')
      end
    end

    context 'with onDisappear' do
      it 'generates DisposableEffect code' do
        json_data = { 'onDisappear' => 'cleanup' }
        result = described_class.build_lifecycle_effects(json_data, 1, imports)
        expect(result[:before]).to include('DisposableEffect(Unit)')
        expect(result[:before]).to include('onDispose {')
        expect(result[:before]).to include('data.cleanup?.invoke()')
      end

      it 'handles handler with colon' do
        json_data = { 'onDisappear' => 'cleanup:' }
        result = described_class.build_lifecycle_effects(json_data, 1, imports)
        expect(result[:before]).to include('data.cleanup?.invoke()')
      end

      it 'strips @{} binding syntax' do
        json_data = { 'onDisappear' => '@{onCleanup}' }
        result = described_class.build_lifecycle_effects(json_data, 1, imports)
        expect(result[:before]).to include('data.onCleanup?.invoke()')
        expect(result[:before]).not_to include('@{')
      end

      it 'adds disposable_effect import' do
        json_data = { 'onDisappear' => 'cleanup' }
        described_class.build_lifecycle_effects(json_data, 1, imports)
        expect(imports).to include(:disposable_effect)
      end

      it 'includes onDisappear comment' do
        json_data = { 'onDisappear' => 'cleanup' }
        result = described_class.build_lifecycle_effects(json_data, 1, imports)
        expect(result[:before]).to include('// onDisappear lifecycle event')
      end
    end

    context 'with both lifecycle events' do
      it 'generates both effects' do
        json_data = { 'onAppear' => 'loadData', 'onDisappear' => 'cleanup' }
        result = described_class.build_lifecycle_effects(json_data, 1, imports)
        expect(result[:before]).to include('LaunchedEffect(Unit)')
        expect(result[:before]).to include('DisposableEffect(Unit)')
        expect(result[:before]).to include('data.loadData?.invoke()')
        expect(result[:before]).to include('data.cleanup?.invoke()')
      end

      it 'adds both imports' do
        json_data = { 'onAppear' => 'loadData', 'onDisappear' => 'cleanup' }
        described_class.build_lifecycle_effects(json_data, 1, imports)
        expect(imports).to include(:launched_effect)
        expect(imports).to include(:disposable_effect)
      end
    end

    context 'without lifecycle events' do
      it 'returns empty before/after' do
        json_data = { 'type' => 'View' }
        result = described_class.build_lifecycle_effects(json_data, 1, imports)
        expect(result[:before]).to eq('')
        expect(result[:after]).to eq('')
      end

      it 'does not add imports' do
        json_data = { 'type' => 'View' }
        described_class.build_lifecycle_effects(json_data, 1, imports)
        expect(imports).not_to include(:launched_effect)
        expect(imports).not_to include(:disposable_effect)
      end
    end

    context 'with depth indentation' do
      it 'applies correct indentation at depth 0' do
        json_data = { 'onAppear' => 'loadData' }
        result = described_class.build_lifecycle_effects(json_data, 0, imports)
        expect(result[:before]).to include('LaunchedEffect(Unit) {')
        expect(result[:before]).to include('    data.loadData?.invoke()')
      end

      it 'applies correct indentation at depth 2' do
        json_data = { 'onAppear' => 'loadData' }
        result = described_class.build_lifecycle_effects(json_data, 2, imports)
        expect(result[:before]).to include('        LaunchedEffect(Unit) {')
        expect(result[:before]).to include('            data.loadData?.invoke()')
      end
    end
  end

  # Regression: kjui-responsive-centerhorizontal-modifier-order-not-centered.
  # When `width: matchParent` (→ `.fillMaxWidth()`), `maxWidth: N` (→
  # `.widthIn(max = N.dp)`), and an alignment anchor like `centerHorizontal:
  # true` (→ `.wrapContentWidth(Alignment.CenterHorizontally)` via the
  # ScopeFree branch of build_alignment) all coexist, the chain must end up
  # as `.fillMax<Axis>() → .wrapContent<Axis>(Alignment.X) → .<axis>In(...)`.
  # The default concat order produces `wrapContent → axisIn → fillMax`,
  # which leaves the maxWidth-clamped child flush-left on Android because
  # `wrapContentWidth` aligns within the child's own (clamped) bounds, not
  # the parent's full width.
  describe '.reorder_alignment_anchor!' do
    it 'moves fillMaxWidth before wrapContentWidth(CenterHorizontally) when widthIn is also present' do
      modifiers = [
        '.testTag("mypage_content_container")',
        '.semantics { testTagsAsResourceId = true }',
        '.wrapContentWidth(Alignment.CenterHorizontally)',
        '.widthIn(max = 960.dp)',
        '.fillMaxWidth()',
        '.wrapContentHeight()',
        '.padding(bottom = 40.dp)'
      ]
      described_class.reorder_alignment_anchor!(modifiers)

      fill_idx = modifiers.index('.fillMaxWidth()')
      wrap_idx = modifiers.index('.wrapContentWidth(Alignment.CenterHorizontally)')
      in_idx = modifiers.index('.widthIn(max = 960.dp)')

      expect(fill_idx).to be < wrap_idx
      expect(wrap_idx).to be < in_idx
    end

    it 'reorders the same pattern with Alignment.Start (alignLeft + maxWidth)' do
      modifiers = [
        '.wrapContentWidth(Alignment.Start)',
        '.widthIn(max = 480.dp)',
        '.fillMaxWidth()'
      ]
      described_class.reorder_alignment_anchor!(modifiers)
      expect(modifiers).to eq([
        '.fillMaxWidth()',
        '.wrapContentWidth(Alignment.Start)',
        '.widthIn(max = 480.dp)'
      ])
    end

    it 'reorders the same pattern with Alignment.End (alignRight + maxWidth)' do
      modifiers = [
        '.wrapContentWidth(Alignment.End)',
        '.widthIn(max = 480.dp)',
        '.fillMaxWidth()'
      ]
      described_class.reorder_alignment_anchor!(modifiers)
      expect(modifiers).to eq([
        '.fillMaxWidth()',
        '.wrapContentWidth(Alignment.End)',
        '.widthIn(max = 480.dp)'
      ])
    end

    it 'applies symmetrically on the height axis when heightIn coexists with wrapContentHeight(Alignment.X)' do
      modifiers = [
        '.wrapContentHeight(Alignment.Bottom)',
        '.heightIn(max = 400.dp)',
        '.fillMaxHeight()'
      ]
      described_class.reorder_alignment_anchor!(modifiers)
      expect(modifiers).to eq([
        '.fillMaxHeight()',
        '.wrapContentHeight(Alignment.Bottom)',
        '.heightIn(max = 400.dp)'
      ])
    end

    it 'leaves the chain alone when widthIn is absent (no maxWidth cap, no misalignment risk)' do
      modifiers = [
        '.wrapContentWidth(Alignment.CenterHorizontally)',
        '.fillMaxWidth()'
      ]
      described_class.reorder_alignment_anchor!(modifiers)
      expect(modifiers).to eq([
        '.wrapContentWidth(Alignment.CenterHorizontally)',
        '.fillMaxWidth()'
      ])
    end

    it 'leaves the chain alone when wrapContent<Axis> has no Alignment argument (plain wrapContent)' do
      modifiers = [
        '.wrapContentWidth()',
        '.widthIn(max = 960.dp)',
        '.fillMaxWidth()'
      ]
      described_class.reorder_alignment_anchor!(modifiers)
      expect(modifiers).to eq([
        '.wrapContentWidth()',
        '.widthIn(max = 960.dp)',
        '.fillMaxWidth()'
      ])
    end

    it 'is a no-op when the chain is already in the correct order' do
      modifiers = [
        '.fillMaxWidth()',
        '.wrapContentWidth(Alignment.CenterHorizontally)',
        '.widthIn(max = 960.dp)'
      ]
      described_class.reorder_alignment_anchor!(modifiers)
      expect(modifiers).to eq([
        '.fillMaxWidth()',
        '.wrapContentWidth(Alignment.CenterHorizontally)',
        '.widthIn(max = 960.dp)'
      ])
    end
  end

  # `onclick` is declared ["string", "array"] — the array names several
  # handlers to call in the order written. `get_event_handler_call` used to
  # call `match?` straight on the value, so an array did not emit wrong code:
  # it raised NoMethodError and killed the whole android generation, for a
  # shape the SSoT allows (plan 49 lane C; D probed all three converters).
  # The semantics come from the ios converter, which already implemented
  # "a bare string, or an array of them to call in order".
  describe '.get_event_handler_call with an array' do
    it 'calls every handler in the order written' do
      result = described_class.get_event_handler_call(%w[confPush confPop])
      expect(result).to eq('data.confPush?.invoke(); data.confPop?.invoke()')
    end

    it 'still resolves a binding spelling inside the array' do
      result = described_class.get_event_handler_call(['confPush', '@{onTap}'])
      expect(result).to eq('data.confPush?.invoke(); data.onTap?.invoke()')
    end

    it 'leaves the single-string form exactly as before' do
      expect(described_class.get_event_handler_call('confPush')).to eq('data.confPush?.invoke()')
      expect(described_class.get_event_handler_call('@{onTap}')).to eq('data.onTap?.invoke()')
    end

    it 'sequences the calls inside .clickable too' do
      result = described_class.build_clickable({ 'onclick' => %w[confPush confPop] }, Set.new)
      expect(result).to include('.clickable { data.confPush?.invoke(); data.confPop?.invoke() }')
    end
  end

  describe '.build_long_pressable' do
    before do
      KjuiTools::Compose::Helpers::ResourceResolver.data_definitions = {}
    end

    it 'emits an Initial-pass pointerInput long-press detector for a binding handler' do
      imports = Set.new
      json_data = { 'onLongPress' => '@{onCellLongPress}' }
      result = described_class.build_long_pressable(json_data, imports)

      expect(result.length).to eq(1)
      gesture = result.first
      expect(gesture).to include('.pointerInput(data) {')
      expect(gesture).to include('awaitEachGesture {')
      # Initial pass so inner clickables (Button etc.) cannot starve the detector
      expect(gesture).to include('awaitFirstDown(requireUnconsumed = false, pass = PointerEventPass.Initial)')
      expect(gesture).to include('withTimeout(viewConfiguration.longPressTimeoutMillis)')
      expect(gesture).to include('PointerEventTimeoutCancellationException')
      expect(gesture).to include('data.onCellLongPress?.invoke()')
      # Remaining events consumed so the inner onClick does not also fire
      expect(gesture).to include('it.consume()')
      expect(imports).to include(:long_press_gesture)
    end

    # ticket kjui-long-press-fires-during-scroll: the wait only watched for
    # the finger to lift, so a slow scroll fired the press on time alone and
    # the consume after it stopped the scroll. The rules detectTapGestures
    # and combinedClickable keep end the wait with no press (measured, API 35
    # emulator, KotlinJsonUI conformance-host LongPressScrollProbeTest).
    it 'ends the wait with no press on a lift, a lost finger, the slop, leaving the node or a consume' do
      imports = Set.new
      gesture = described_class.build_long_pressable({ 'onLongPress' => '@{onHold}' }, imports).first
      wait = gesture[/withTimeout\(viewConfiguration\.longPressTimeoutMillis\) \{(.*?)\} catch/m, 1]

      expect(gesture).to include('val down = awaitFirstDown(requireUnconsumed = false, pass = PointerEventPass.Initial)')
      expect(wait).to include('val change = event.changes.firstOrNull { it.id == down.id } ?: break')
      expect(wait).to include('if (!change.pressed) break')
      expect(wait).to include('if ((change.position - down.position).getDistance() > viewConfiguration.touchSlop) break')
      expect(wait).to include('if (change.isOutOfBounds(size, extendedTouchPadding)) break')
      # a scrolling parent consumes in the Main pass, after Initial
      expect(wait).to include('if (awaitPointerEvent(PointerEventPass.Final).changes.any { it.isConsumed }) break')
      expect(wait).not_to include('while (event.changes.any { it.pressed })')
      expect(imports).to include(:long_press_gesture)
      expect(KjuiTools::Compose::Helpers::ImportManager.get_imports_map[:long_press_gesture])
        .to include('import androidx.compose.ui.input.pointer.isOutOfBounds')
    end

    it 'returns no modifiers without onLongPress' do
      result = described_class.build_long_pressable({ 'onClick' => '@{onTap}' }, Set.new)
      expect(result).to be_empty
    end

    it 'resolves binding handlers with viewId argument via data definitions' do
      KjuiTools::Compose::Helpers::ResourceResolver.data_definitions = {
        'onRowLongPress' => { 'class' => '((String) -> Unit)?' }
      }
      json_data = { 'id' => 'row_item', 'onLongPress' => '@{onRowLongPress}' }
      result = described_class.build_long_pressable(json_data, Set.new)
      expect(result.first).to include('data.onRowLongPress?.invoke("row_item")')
    end

    it 'resolves plain method-name handlers like camelCase onClick' do
      json_data = { 'onLongPress' => 'handleLongPress' }
      result = described_class.build_long_pressable(json_data, Set.new)
      expect(result.first).to include('data.handleLongPress?.invoke()')
    end
  end

  describe '.build_clickable with onLongPress' do
    before do
      KjuiTools::Compose::Helpers::ResourceResolver.data_definitions = {}
    end

    it 'emits the long-press detector before .clickable so long press cancels click' do
      imports = Set.new
      json_data = { 'onClick' => '@{onTap}', 'onLongPress' => '@{onHold}' }
      result = described_class.build_clickable(json_data, imports)

      expect(result.length).to eq(2)
      expect(result.first).to include('.pointerInput(data) {')
      expect(result.first).to include('data.onHold?.invoke()')
      expect(result.last).to include('.clickable { data.onTap?.invoke() }')
      expect(imports).to include(:clickable)
      expect(imports).to include(:long_press_gesture)
    end

    it 'emits only the long-press detector when no onClick is present' do
      imports = Set.new
      json_data = { 'onLongPress' => '@{onHold}' }
      result = described_class.build_clickable(json_data, imports)

      expect(result.length).to eq(1)
      expect(result.first).to include('.pointerInput(data) {')
      expect(result.join).not_to include('.clickable')
      expect(imports).not_to include(:clickable)
    end

    it 'keeps plain .clickable output unchanged without onLongPress' do
      imports = Set.new
      json_data = { 'onClick' => '@{onTap}' }
      result = described_class.build_clickable(json_data, imports)
      expect(result).to eq(['.clickable { data.onTap?.invoke() }'])
    end
  end

  describe '.build_pannable' do
    before do
      KjuiTools::Compose::Helpers::ResourceResolver.data_definitions = {}
    end

    it "emits KotlinJsonUI's jsonUIPanGesture keyed on data, never a bare drag detector" do
      imports = Set.new
      result = described_class.build_pannable({ 'onPan' => '@{onSurfacePan}' }, imports)

      expect(result.length).to eq(1)
      gesture = result.first
      # The translation since the gesture began is jsonUIPanGesture's (KotlinJsonUI >= 2.65.0): it also consumes the
      # moves that went nowhere, which a bare detectDragGestures let through to the scroll around the node.
      expect(gesture).to include('.jsonUIPanGesture(data) { total ->')
      expect(gesture).not_to include('detectDragGestures')
      expect(gesture).to include('data.onSurfacePan?.invoke()')
      expect(imports).to include(:pan_gesture)
      expect(KjuiTools::Compose::Helpers::ImportManager.get_imports_map[:pan_gesture])
        .to eq(['import com.kotlinjsonui.components.jsonUIPanGesture'])
    end

    it 'passes the Offset payload when the handler declares it' do
      KjuiTools::Compose::Helpers::ResourceResolver.data_definitions = {
        'onSurfacePan' => { 'class' => '((Offset) -> Unit)?' }
      }
      result = described_class.build_pannable({ 'onPan' => '@{onSurfacePan}' }, Set.new)
      expect(result.first).to include('data.onSurfacePan?.invoke(total)')
    end

    it 'returns no modifiers without onPan and ignores non-binding values' do
      expect(described_class.build_pannable({}, Set.new)).to be_empty
      expect(described_class.build_pannable({ 'onPan' => 'plainName' }, Set.new)).to be_empty
    end
  end

  describe '.build_pinchable' do
    before do
      KjuiTools::Compose::Helpers::ResourceResolver.data_definitions = {}
    end

    it 'emits a zoom loop with per-gesture cumulative scale' do
      imports = Set.new
      result = described_class.build_pinchable({ 'onPinch' => '@{onSurfacePinch}' }, imports)

      expect(result.length).to eq(1)
      gesture = result.first
      expect(gesture).to include('.pointerInput(data) {')
      expect(gesture).to include('awaitFirstDown(requireUnconsumed = false)')
      # Scale resets per gesture — the reason this is a raw loop and not
      # detectTransformGestures (which has no gesture-start hook)
      expect(gesture).to include('var scale = 1f')
      expect(gesture).to include('event.calculateZoom()')
      expect(gesture).to include('scale *= zoom')
      # zoom == 1f (single pointer) must not consume or fire
      expect(gesture).to include('if (zoom != 1f)')
      expect(gesture).to include('data.onSurfacePinch?.invoke()')
      expect(imports).to include(:pinch_gesture)
    end

    it 'passes the Float scale payload when the handler declares it' do
      KjuiTools::Compose::Helpers::ResourceResolver.data_definitions = {
        'onSurfacePinch' => { 'class' => '((Float) -> Unit)?' }
      }
      result = described_class.build_pinchable({ 'onPinch' => '@{onSurfacePinch}' }, Set.new)
      expect(result.first).to include('data.onSurfacePinch?.invoke(scale)')
    end

    it 'returns no modifiers without onPinch' do
      expect(described_class.build_pinchable({ 'onClick' => '@{onTap}' }, Set.new)).to be_empty
    end
  end

  describe '.build_clickable with onPan/onPinch' do
    before do
      KjuiTools::Compose::Helpers::ResourceResolver.data_definitions = {}
    end

    it 'emits pan and pinch detectors alongside .clickable' do
      imports = Set.new
      json_data = { 'onClick' => '@{onTap}', 'onPan' => '@{onDrag}', 'onPinch' => '@{onZoom}' }
      result = described_class.build_clickable(json_data, imports)

      expect(result.length).to eq(3)
      expect(result[0]).to include('jsonUIPanGesture')
      expect(result[1]).to include('calculateZoom')
      expect(result[2]).to include('.clickable { data.onTap?.invoke() }')
    end

    it 'emits gesture detectors on a container with no onClick' do
      result = described_class.build_clickable({ 'onPan' => '@{onDrag}' }, Set.new)
      expect(result.length).to eq(1)
      expect(result.first).to include('jsonUIPanGesture')
      expect(result.join).not_to include('.clickable')
    end
  end

  describe '.format with multi-line modifiers' do
    it 'indents every line of a single multi-line modifier' do
      gesture = ".pointerInput(data) {\n    awaitEachGesture {\n    }\n}"
      result = described_class.format([gesture], 0)
      lines = result.split("\n")
      expect(lines).to include('    modifier = Modifier')
      expect(lines).to include('        .pointerInput(data) {')
      expect(lines).to include('            awaitEachGesture {')
      expect(lines).to include('        }')
    end
  end
end

# `enabled` is declared boolean|binding on `common`, so it may appear on any
# node — and the Compose codegen read it on none of them: a View with
# `enabled: "@{x}"` stayed clickable.
RSpec.describe KjuiTools::Compose::Helpers::ModifierBuilder, 'enabled' do
  let(:required_imports) { Set.new }

  def clickable(extra)
    described_class.build_clickable(
      { 'type' => 'View', 'id' => 'w', 'onClick' => '@{tap}' }.merge(extra), required_imports
    ).join("\n")
  end

  it 'gates the click on a binding' do
    expect(clickable('enabled' => '@{isEnabled}'))
      .to include('.clickable(enabled = (data.isEnabled ?: false)) {')
  end

  it 'gates it on the literal false' do
    expect(clickable('enabled' => false)).to include('.clickable(enabled = false) {')
  end

  # true is the default and needs no gate.
  it 'leaves the click ungated for true or absent' do
    expect(clickable('enabled' => true)).to include('.clickable {')
    expect(clickable({})).to include('.clickable {')
  end

  # A click-gated node is still `enabled` in the a11y tree, and the a11y tree is
  # the only thing a UI test can observe (`assert: "disabled"` reads it).
  describe 'a11y' do
    it 'marks the node disabled, checking inside the semantics lambda' do
      expect(clickable('enabled' => '@{isEnabled}'))
        .to include('.semantics { if (!(data.isEnabled ?: false)) disabled() }')
      expect(required_imports).to include(:semantics_disabled)
    end

    it 'marks it unconditionally for the literal false' do
      expect(clickable('enabled' => false)).to include('.semantics { disabled() }')
    end

    it 'marks a node with no click handler too' do
      result = described_class.build_clickable(
        { 'type' => 'View', 'id' => 'w', 'enabled' => '@{isEnabled}' }, required_imports
      ).join("\n")
      expect(result).to include('disabled()')
      expect(result).not_to include('.clickable')
    end

    it 'adds nothing when enabled is absent' do
      expect(clickable({})).not_to include('disabled()')
    end
  end
end

# canTap gates the TAP; userInteractionEnabled blocks the whole subtree. Both
# are declared boolean|binding on `common`, and the Compose codegen read
# neither.
RSpec.describe KjuiTools::Compose::Helpers::ModifierBuilder, 'touch gating' do
  let(:required_imports) { Set.new }

  def clickable(extra)
    described_class.build_clickable(
      { 'type' => 'View', 'id' => 'w', 'onClick' => '@{tap}' }.merge(extra), required_imports
    ).join("\n")
  end

  # canTap decides whether there is a click; `enabled` whether it is
  # enabled. Compose's clickable marks a node disabled() while it is not
  # enabled, so a gate passed as `clickable(enabled = … && canTap)` made a
  # merely gated view — a Switch still switching under it — read as disabled
  # (measured, API 35 emulator, KotlinJsonUI conformance-host
  # CanTapGateProbeTest). An arm that looked for no `disabled()` in the
  # emission passed that form.
  describe 'canTap' do
    it 'emits no click on the literal false: what no onClick emits' do
      expect(clickable('canTap' => false)).to eq('')
      expect(clickable('canTap' => false, 'enabled' => '@{isEnabled}'))
        .to eq(described_class.build_clickable({ 'type' => 'View', 'id' => 'w', 'enabled' => '@{isEnabled}' }, Set.new).join("\n"))
    end

    it 'attaches the click while a binding resolves true' do
      expect(clickable('canTap' => '@{isTappable}'))
        .to eq('.then(if ((data.isTappable ?: false)) Modifier.clickable { data.tap?.invoke() } else Modifier)')
    end

    it 'leaves the enabled state to enabled alone' do
      expect(clickable('enabled' => '@{isEnabled}', 'canTap' => '@{isTappable}')).to eq(
        ".then(if ((data.isTappable ?: false)) Modifier.clickable(enabled = (data.isEnabled ?: false)) { data.tap?.invoke() } else Modifier)\n" \
        '.semantics { if (!(data.isEnabled ?: false)) disabled() }'
      )
    end

    it 'emits Kotlin that compiles' do
      emitted = clickable('enabled' => '@{isEnabled}', 'canTap' => '@{isTappable}').lines.first.strip
      expect(<<~KOTLIN).to compile_as_kotlin
        interface Modifier {
            infix fun then(other: Modifier): Modifier = this
            companion object : Modifier
        }
        fun Modifier.clickable(enabled: Boolean = true, onClick: () -> Unit): Modifier = this
        class Data(val tap: (() -> Unit)? = null, val isTappable: Boolean? = null, val isEnabled: Boolean? = null)
        fun chain(data: Data): Modifier = Modifier#{emitted}
      KOTLIN
    end
  end

  describe 'userInteractionEnabled' do
    # Compose has no allowsHitTesting, so the events are consumed in the Initial
    # pass, before any child sees them.
    it 'consumes pointer events in the Initial pass on a binding' do
      result = clickable('userInteractionEnabled' => '@{isInteractive}')
      expect(result).to include('.pointerInput((data.isInteractive ?: false)) {')
      expect(result).to include('if (!((data.isInteractive ?: false))) {')
      expect(result).to include('awaitPointerEvent(PointerEventPass.Initial).changes.forEach { it.consume() }')
      expect(required_imports).to include(:interaction_blocker)
    end

    # `if (!(false))` would trip the "condition is always true" warning, and the
    # build gate tolerates zero warnings.
    it 'emits an unconditional blocker for the literal false' do
      result = clickable('userInteractionEnabled' => false)
      expect(result).to include('.pointerInput(Unit) {')
      expect(result).not_to include('if (!(false))')
    end

    it 'emits nothing for true or absent' do
      expect(clickable('userInteractionEnabled' => true)).not_to include('pointerInput')
      expect(clickable({})).not_to include('pointerInput')
    end

    # It blocks the subtree; it is not a click gate, so it leaves the click alone.
    it 'leaves the clickable ungated' do
      expect(clickable('userInteractionEnabled' => '@{isInteractive}')).to include('.clickable {')
    end
  end
end

# Plan 49 lane C — the bound forms 41 confirmed as defects on android. Every
# one of these used to emit either a non-program or a frozen constant.
RSpec.describe KjuiTools::Compose::Helpers::ModifierBuilder do
  around do |example|
    KjuiTools::Compose::Helpers::ResourceResolver.data_definitions = {}
    example.run
    KjuiTools::Compose::Helpers::ResourceResolver.data_definitions = {}
  end

  describe 'bound dimensions (was: bound-uncompilable)' do
    it 'emits a Dp expression for a bound padding instead of `@{v}.dp`' do
      result = described_class.build_padding('paddingTop' => '@{gap}')
      expect(result).to eq(['.padding(top = (data.gap?.dp ?: 0.dp))'])
    end

    it 'leaves a numeric padding byte-identical' do
      expect(described_class.build_padding('paddingTop' => 12)).to eq(['.padding(top = 12.dp)'])
    end

    # The unresolved value of a bound MAXIMUM is unbounded, not zero — a
    # `widthIn(max = 0.dp)` annihilates the view. A bound MINIMUM is the
    # opposite: 0 is a no-op, which is exactly the right unresolved
    # behaviour. Plan 49 lane C, from B's lane ("does the fallback collide
    # with the attribute's own unset value?").
    it 'emits Dp expressions for bound min/max, with an unbounded max fallback' do
      result = described_class.build_size({ 'minWidth' => '@{lo}', 'maxWidth' => '@{hi}' }, nil, Set.new)
      expect(result).to eq(['.widthIn(min = (data.lo?.dp ?: 0.dp), max = (data.hi?.dp ?: Dp.Infinity))'])
      # With no import set nothing imports `Dp`, so it is written whole
      # (compiled in size_stage_without_an_import_set_spec.rb).
      expect(described_class.build_size('maxWidth' => '@{hi}'))
        .to eq(['.widthIn(max = (data.hi?.dp ?: androidx.compose.ui.unit.Dp.Infinity))'])
    end

    it 'registers the Dp import only when an unbounded max is actually emitted' do
      imports = Set.new
      described_class.build_size({ 'maxWidth' => '@{hi}' }, nil, imports)
      expect(imports).to include(:dp_infinity)

      static = Set.new
      described_class.build_size({ 'maxWidth' => 320 }, nil, static)
      expect(static).not_to include(:dp_infinity)
    end

  end

  describe 'bound alignment flags (was: bound-frozen)' do
    it 'no longer freezes a bound alignTop permanently ON' do
      result = described_class.build_alignment({ 'alignTop' => '@{pinned}' }, nil, 'Row')
      expect(result).to eq(['.then(when { (data.pinned ?: false) -> Modifier.align(Alignment.Top); else -> Modifier })'])
    end

    it 'keeps a statically-true alignTop byte-identical' do
      expect(described_class.build_alignment({ 'alignTop' => true }, nil, 'Row')).to eq(['.align(Alignment.Top)'])
    end

    it 'preserves the Box priority order when a guard is bound' do
      # `alignLeft && alignRight` centres horizontally, and that pair still has
      # to beat the single-flag arms below it.
      result = described_class.build_alignment(
        { 'alignLeft' => true, 'alignRight' => '@{wide}' }, nil, 'Box'
      ).join
      expect(result.index('BiasAlignment(0f, 0f)')).to be < result.index('BiasAlignment(-1f, -1f)')
    end

    it 'registers the BiasAlignment import when any runtime arm uses it' do
      imports = Set.new
      described_class.build_alignment({ 'centerHorizontal' => '@{c}' }, imports, 'Box')
      expect(imports).to include(:bias_alignment)
    end
  end

  describe 'bound weight (was: dropped by `.to_f > 0`)' do
    it 'lifts the positive-weight guard to runtime instead of dropping the binding' do
      result = described_class.build_weight({ 'weight' => '@{w}' }, 'Row')
      expect(result.join).to include('if ((data.w?.toFloat() ?: 0.0f) > 0f)')
    end

    it 'keeps a numeric weight byte-identical' do
      expect(described_class.build_weight({ 'weight' => 1 }, 'Row')).to eq(['.weight(1f)'])
    end
  end

  describe 'clipToBounds (was: bound-frozen)' do
    it 'guards a bound clipToBounds at runtime' do
      expect(described_class.build_background('clipToBounds' => '@{clip}'))
        .to eq(['.then(if ((data.clip ?: false)) Modifier.clipToBounds() else Modifier)'])
    end
  end

  # The recorded ruling, not an inference: `shared/core/attribute_semantics.json`
  # #semantics.border says the width+color PAIR requests a border and neither
  # half summons one alone, with no default border colour (2026-08-03 user
  # ruling; the gray-default direction of d2c8628 was tried and retracted).
  # Its five `observable` entries are a machine gate, so making any single
  # declaration active turns `gate --cross-effect` red.
  describe 'half-declared borders stay inert (recorded ruling)' do
    it 'draws nothing when only the width is declared' do
      expect(described_class.build_background('borderWidth' => 2).join).not_to include('.border(')
    end

    it 'draws nothing when only the colour is declared' do
      expect(described_class.build_background('borderColor' => '#FF0000').join).not_to include('.border(')
    end

    it 'draws nothing when only the style is declared' do
      expect(described_class.build_background('borderStyle' => 'dashed').join).not_to include('Border(')
    end

    it 'still draws — and still compiles — when the pair is declared with a bound width' do
      mods = described_class.build_background('borderColor' => '#FF0000', 'borderWidth' => '@{w}').join
      expect(mods).to include('.border((data.w?.dp ?: 0.dp)')
      expect(mods).not_to include('@{')
    end
  end

  describe 'common.tapBackground / tintColor (was: unread on the shared path)' do
    # tapBackground is the background while a node with a click is PRESSED
    # (jsonui-cli 1.9.0) — not the colour `highlighted` swaps in, which this
    # example used to pin (`tapBackground ?: highlightBackground`).
    it 'draws tapBackground while a node with a click is pressed, not while it is highlighted' do
      highlighted = described_class.build_background('background' => '#FFFFFF',
                                                     'highlighted' => true,
                                                     'tapBackground' => '#FF0000')
      expect(highlighted.join).not_to include('parseColor("#FF0000")')
      pressed = described_class.build_background('background' => '#FFFFFF',
                                                 'onClick' => '@{onTap}',
                                                 'tapBackground' => '#FF0000')
      expect(pressed.join).to include('if (isPressed) Color(android.graphics.Color.parseColor("#FF0000")) ' \
                                      'else Color(android.graphics.Color.parseColor("#FFFFFF"))')
    end

    # `tintColor` is an ACCENT colour, not a paint-over: sjui emits `.tint(...)`
    # and rjui `accentColor`. Compose's peer is `LocalContentColor`, which is a
    # CompositionLocalProvider wrapping the content — not something a modifier
    # list can express. A `drawWithContent { ... colorResource(...) }` emit was
    # tried here and withdrawn: it repainted the whole node (children included)
    # in a flat colour, and `colorResource` is `@Composable` so it cannot be
    # called from a draw lambda at all. Recorded in the lane report as needing
    # a wrapper rather than a modifier.
    it 'does not paint over a plain node that declares tintColor' do
      expect(described_class.build_background('background' => '#FFFFFF', 'tintColor' => '#FF0000').join)
        .not_to include('drawWithContent')
    end
  end
end

# Plan 49 lane C. `heightWeight` is the vertical spelling of `weight`, and it
# was consulted without ever being emitted: build_size reads it to decide an
# explicit height is absent and that the node fills its slot, then no
# `.weight(...)` was produced — so declaring it changed the layout's shape
# without distributing anything.
RSpec.describe KjuiTools::Compose::Helpers::ModifierBuilder do
  describe '.build_weight with heightWeight' do
    it 'distributes on the vertical axis inside a Column' do
      expect(described_class.build_weight({ 'heightWeight' => 2 }, 'Column')).to eq(['.weight(2f)'])
    end

    it 'stays out of a Row — it is the vertical share' do
      expect(described_class.build_weight({ 'heightWeight' => 2 }, 'Row')).to be_empty
    end

    it 'wins over the shorthand in a Column, being the axis-specific spelling' do
      expect(described_class.build_weight({ 'weight' => 1, 'heightWeight' => 3 }, 'Column'))
        .to eq(['.weight(3f)'])
    end

    it 'leaves the shorthand exactly as it was in both scopes' do
      # No existing output may move: `weight` keeps meaning what it meant.
      expect(described_class.build_weight({ 'weight' => 1 }, 'Column')).to eq(['.weight(1f)'])
      expect(described_class.build_weight({ 'weight' => 1 }, 'Row')).to eq(['.weight(1f)'])
    end

    it 'lifts the positive-weight guard to runtime for a bound value' do
      out = described_class.build_weight({ 'heightWeight' => '@{hw}' }, 'Column').join
      expect(out).to include('> 0f)')
      expect(out).to include('Modifier.weight(')
    end

    it 'emits nothing without a distributing parent' do
      expect(described_class.build_weight({ 'heightWeight' => 2 }, nil)).to be_empty
    end
  end

  # E's ruling (51-E f433580): absoluteOffset, not offset and not
  # graphicsLayer. graphicsLayer translates at draw time and leaves the touch
  # target behind, which silently breaks the COMMON onClick/canTap
  # declarations; plain `offset` mirrors under RTL, and `offsetX` is an
  # absolute-axis spelling like leftMargin.
  describe '.build_offset' do
    let(:imports) { Set.new }

    it 'emits nothing when neither axis is declared' do
      expect(described_class.build_offset({}, imports)).to be_empty
      expect(imports).to be_empty
    end

    it 'fills the undeclared axis with zero rather than dropping the call' do
      expect(described_class.build_offset({ 'offsetX' => 10 }, imports))
        .to eq(['.absoluteOffset(x = 10.dp, y = 0.dp)'])
      expect(imports).to include(:absolute_offset)
    end

    it 'carries both axes and a negative value' do
      expect(described_class.build_offset({ 'offsetX' => 10, 'offsetY' => -5 }, imports))
        .to eq(['.absoluteOffset(x = 10.dp, y = -5.dp)'])
    end

    # `["number", "binding"]` — a raw interpolation would put `@{v}.dp` in
    # code position.
    it 'keeps the bound face' do
      out = described_class.build_offset({ 'offsetY' => '@{dy}' }, imports).join
      expect(out).to include('y = (data.dy?.dp ?: 0.dp)')
      expect(out).not_to include('@{')
    end

    # The RTL-aware variant would mirror an X spelling.
    it 'never reaches for the mirroring variant' do
      expect(described_class.build_offset({ 'offsetX' => 10 }, imports).join)
        .not_to match(/\.offset\(|graphicsLayer/)
    end
  end
end
