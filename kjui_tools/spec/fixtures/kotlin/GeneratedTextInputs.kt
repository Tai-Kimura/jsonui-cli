// Written by jsonui-cli kjui_tools/spec/support/generated_text_inputs.rb: the inputs are the generator's own output.
// Do not edit; rewrite it there and copy it.
package com.kotlinjsonui.generated

import androidx.compose.foundation.layout.requiredHeight
import androidx.compose.foundation.layout.requiredWidth
import androidx.compose.foundation.text.input.TextFieldState
import androidx.compose.foundation.text.input.rememberTextFieldState
import androidx.compose.material3.LocalTextStyle
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.unit.TextUnit
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.kotlinjsonui.components.CustomTextField
import com.kotlinjsonui.components.CustomTextFieldWithMargins
import com.kotlinjsonui.core.Configuration
import com.kotlinjsonui.core.FontSpec
import com.kotlinjsonui.core.ResolvedFont
import com.kotlinjsonui.core.jsonUIFontSize
import com.kotlinjsonui.core.jsonUILetterSpacing
import com.kotlinjsonui.core.jsonUILineHeight

class GeneratedTextInputsData(val on: Boolean?, val disabledColour: Color?)

@Composable
fun GeneratedTextInputs(case: String, data: GeneratedTextInputsData) {
    when (case) {
        "TextField.literal" -> {
            val textFieldState_field1 = rememberTextFieldState(initialText = "")
            val resolved_textfield2 = Configuration.Font.resolve(FontSpec(
                family = null,
                weight = LocalTextStyle.current.fontWeight,
                size = null,
                italic = false
            ))
            CustomTextField(
                state = textFieldState_field1,
                modifier = Modifier
                    .requiredWidth(200.dp)
                    .requiredHeight(100.dp),
                backgroundColor = Color(android.graphics.Color.parseColor("#0000FF")),
                disabledBackgroundColor = Color(android.graphics.Color.parseColor("#999999")),
                textStyle = TextStyle(fontFamily = resolved_textfield2.family, fontWeight = resolved_textfield2.weight, fontSize = jsonUIFontSize(resolved_textfield2.size ?: Configuration.TextField.defaultFontSize.sp), letterSpacing = jsonUILetterSpacing(), fontStyle = resolved_textfield2.style, color = Configuration.TextField.defaultTextColor),
                enabled = false
            )
        }
        "TextField.bound" -> {
            val textFieldState_field3 = rememberTextFieldState(initialText = "")
            val resolved_textfield4 = Configuration.Font.resolve(FontSpec(
                family = null,
                weight = LocalTextStyle.current.fontWeight,
                size = null,
                italic = false
            ))
            CustomTextField(
                state = textFieldState_field3,
                modifier = Modifier
                    .requiredWidth(200.dp)
                    .requiredHeight(100.dp),
                backgroundColor = Color(android.graphics.Color.parseColor("#0000FF")),
                disabledBackgroundColor = Color(android.graphics.Color.parseColor("#999999")),
                textStyle = TextStyle(fontFamily = resolved_textfield4.family, fontWeight = resolved_textfield4.weight, fontSize = jsonUIFontSize(resolved_textfield4.size ?: Configuration.TextField.defaultFontSize.sp), letterSpacing = jsonUILetterSpacing(), fontStyle = resolved_textfield4.style, color = Configuration.TextField.defaultTextColor),
                enabled = (data.on ?: false)
            )
        }
        "TextField.boundColour" -> {
            val textFieldState_field5 = rememberTextFieldState(initialText = "")
            val resolved_textfield6 = Configuration.Font.resolve(FontSpec(
                family = null,
                weight = LocalTextStyle.current.fontWeight,
                size = null,
                italic = false
            ))
            CustomTextField(
                state = textFieldState_field5,
                modifier = Modifier
                    .requiredWidth(200.dp)
                    .requiredHeight(100.dp),
                backgroundColor = Color(android.graphics.Color.parseColor("#0000FF")),
                disabledBackgroundColor = data.disabledColour ?: Color.Unspecified,
                textStyle = TextStyle(fontFamily = resolved_textfield6.family, fontWeight = resolved_textfield6.weight, fontSize = jsonUIFontSize(resolved_textfield6.size ?: Configuration.TextField.defaultFontSize.sp), letterSpacing = jsonUILetterSpacing(), fontStyle = resolved_textfield6.style, color = Configuration.TextField.defaultTextColor),
                enabled = (data.on ?: false)
            )
        }
        "TextField.undeclared" -> {
            val textFieldState_field7 = rememberTextFieldState(initialText = "")
            val resolved_textfield8 = Configuration.Font.resolve(FontSpec(
                family = null,
                weight = LocalTextStyle.current.fontWeight,
                size = null,
                italic = false
            ))
            CustomTextField(
                state = textFieldState_field7,
                modifier = Modifier
                    .requiredWidth(200.dp)
                    .requiredHeight(100.dp),
                backgroundColor = Color(android.graphics.Color.parseColor("#0000FF")),
                textStyle = TextStyle(fontFamily = resolved_textfield8.family, fontWeight = resolved_textfield8.weight, fontSize = jsonUIFontSize(resolved_textfield8.size ?: Configuration.TextField.defaultFontSize.sp), letterSpacing = jsonUILetterSpacing(), fontStyle = resolved_textfield8.style, color = Configuration.TextField.defaultTextColor),
                enabled = (data.on ?: false)
            )
        }
        "TextField.hint" -> {
            val textFieldState_field9 = rememberTextFieldState(initialText = "")
            val resolved_textfield10 = Configuration.Font.resolve(FontSpec(
                family = null,
                weight = LocalTextStyle.current.fontWeight,
                size = null,
                italic = false
            ))
            CustomTextField(
                state = textFieldState_field9,
                modifier = Modifier
                    .requiredWidth(200.dp)
                    .requiredHeight(100.dp),
                placeholder = { Text(
                                    text = "HHHH",
                                    color = Configuration.TextField.defaultPlaceholderColor,
                                    fontSize = jsonUIFontSize(32.sp),
                                    letterSpacing = jsonUILetterSpacing(),
                                    style = LocalTextStyle.current.copy(lineHeight = jsonUILineHeight(jsonUIFontSize(32.sp)))
                                ) },
                textStyle = TextStyle(fontFamily = resolved_textfield10.family, fontWeight = resolved_textfield10.weight, fontSize = jsonUIFontSize(resolved_textfield10.size ?: Configuration.TextField.defaultFontSize.sp), letterSpacing = jsonUILetterSpacing(), fontStyle = resolved_textfield10.style, color = Configuration.TextField.defaultTextColor),
                enabled = (data.on ?: false)
            )
        }
        "TextView.literal" -> {
            val textFieldState_textView_0 = rememberTextFieldState(initialText = "")
            val resolved_textview1 = Configuration.Font.resolve(FontSpec(
                family = null,
                weight = LocalTextStyle.current.fontWeight,
                size = null,
                italic = false
            ))
            CustomTextField(
                state = textFieldState_textView_0,
                modifier = Modifier
                    .requiredWidth(200.dp)
                    .requiredHeight(100.dp),
                backgroundColor = Color(android.graphics.Color.parseColor("#0000FF")),
                disabledBackgroundColor = Color(android.graphics.Color.parseColor("#999999")),
                isOutlined = true,
                maxLines = Int.MAX_VALUE,
                singleLine = false,
                textStyle = TextStyle(fontFamily = resolved_textview1.family, fontWeight = resolved_textview1.weight, fontSize = jsonUIFontSize(resolved_textview1.size ?: Configuration.TextField.defaultFontSize.sp), letterSpacing = jsonUILetterSpacing(), fontStyle = resolved_textview1.style),
                enabled = false
            )
        }
        "TextView.bound" -> {
            val textFieldState_textView_0 = rememberTextFieldState(initialText = "")
            val resolved_textview2 = Configuration.Font.resolve(FontSpec(
                family = null,
                weight = LocalTextStyle.current.fontWeight,
                size = null,
                italic = false
            ))
            CustomTextField(
                state = textFieldState_textView_0,
                modifier = Modifier
                    .requiredWidth(200.dp)
                    .requiredHeight(100.dp),
                backgroundColor = Color(android.graphics.Color.parseColor("#0000FF")),
                disabledBackgroundColor = Color(android.graphics.Color.parseColor("#999999")),
                isOutlined = true,
                maxLines = Int.MAX_VALUE,
                singleLine = false,
                textStyle = TextStyle(fontFamily = resolved_textview2.family, fontWeight = resolved_textview2.weight, fontSize = jsonUIFontSize(resolved_textview2.size ?: Configuration.TextField.defaultFontSize.sp), letterSpacing = jsonUILetterSpacing(), fontStyle = resolved_textview2.style),
                enabled = (data.on ?: false)
            )
        }
        "TextView.boundColour" -> {
            val textFieldState_textView_0 = rememberTextFieldState(initialText = "")
            val resolved_textview3 = Configuration.Font.resolve(FontSpec(
                family = null,
                weight = LocalTextStyle.current.fontWeight,
                size = null,
                italic = false
            ))
            CustomTextField(
                state = textFieldState_textView_0,
                modifier = Modifier
                    .requiredWidth(200.dp)
                    .requiredHeight(100.dp),
                backgroundColor = Color(android.graphics.Color.parseColor("#0000FF")),
                disabledBackgroundColor = data.disabledColour ?: Color.Unspecified,
                isOutlined = true,
                maxLines = Int.MAX_VALUE,
                singleLine = false,
                textStyle = TextStyle(fontFamily = resolved_textview3.family, fontWeight = resolved_textview3.weight, fontSize = jsonUIFontSize(resolved_textview3.size ?: Configuration.TextField.defaultFontSize.sp), letterSpacing = jsonUILetterSpacing(), fontStyle = resolved_textview3.style),
                enabled = (data.on ?: false)
            )
        }
        "TextView.undeclared" -> {
            val textFieldState_textView_0 = rememberTextFieldState(initialText = "")
            val resolved_textview4 = Configuration.Font.resolve(FontSpec(
                family = null,
                weight = LocalTextStyle.current.fontWeight,
                size = null,
                italic = false
            ))
            CustomTextField(
                state = textFieldState_textView_0,
                modifier = Modifier
                    .requiredWidth(200.dp)
                    .requiredHeight(100.dp),
                backgroundColor = Color(android.graphics.Color.parseColor("#0000FF")),
                isOutlined = true,
                maxLines = Int.MAX_VALUE,
                singleLine = false,
                textStyle = TextStyle(fontFamily = resolved_textview4.family, fontWeight = resolved_textview4.weight, fontSize = jsonUIFontSize(resolved_textview4.size ?: Configuration.TextField.defaultFontSize.sp), letterSpacing = jsonUILetterSpacing(), fontStyle = resolved_textview4.style),
                enabled = (data.on ?: false)
            )
        }
        "TextView.hint" -> {
            val textFieldState_textView_0 = rememberTextFieldState(initialText = "")
            val resolved_textview5 = Configuration.Font.resolve(FontSpec(
                family = null,
                weight = LocalTextStyle.current.fontWeight,
                size = null,
                italic = false
            ))
            CustomTextField(
                state = textFieldState_textView_0,
                modifier = Modifier
                    .requiredWidth(200.dp)
                    .requiredHeight(100.dp),
                placeholder = {
                    Text(
                        text = "HHHH",
                        color = Configuration.TextField.defaultPlaceholderColor,
                        fontSize = jsonUIFontSize(32.sp),
                        letterSpacing = jsonUILetterSpacing(),
                        style = LocalTextStyle.current.copy(lineHeight = jsonUILineHeight(jsonUIFontSize(32.sp)))
                    )
                },
                isOutlined = true,
                maxLines = Int.MAX_VALUE,
                singleLine = false,
                textStyle = TextStyle(fontFamily = resolved_textview5.family, fontWeight = resolved_textview5.weight, fontSize = jsonUIFontSize(resolved_textview5.size ?: Configuration.TextField.defaultFontSize.sp), letterSpacing = jsonUILetterSpacing(), fontStyle = resolved_textview5.style),
                enabled = (data.on ?: false)
            )
        }
    }
}
