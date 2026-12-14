
"""

This script compiles markdown documents which are translatable or which have dynamic content.

"""

#
# Imports
#
import sys
import argparse
import requests
# import json
import pycountry
import datetime
import babel.dates
import re
import pathlib
import urllib.parse
import string
import os
import math
from pprint import pprint # For debugging
import json

import textwrap

import mfutils
import mflocales

from pathlib import Path

import random

#
# Constants
#

# !! Amend custom_field_labels if you change the UI strings on Gumroad !!

show_locale_threshold = 0.5 # If the translation progress of a locale is greater than this, we show it in the locale picker. (E.g. 0.6 means: Only show locales that are more than 60% complete) || Note: Keep this in sync with `showLocaleThreshold` on the MMF Website.

rtl_languages = ['ar', 'he', 'fa', 'ur', 'ps', 'sd', 'ug', 'yi', 'dv', 'ckb'] # Opus 5.5: Right-to-left languages. Documents in these languages get an RTL layout (See insert_rtl_stuff()) || Note: Keep this in sync with `rtlLocales` on the MMF Website. [Dec 2026]

sales_count_rounder = 100 # Round sales counts to multiple of this number. This is to prevent the acknowledgements file from changing on every sale, which clogs up commit history a bit.

gumroad_sales_cache_file = "Markdown/gumroad_sales_cache.json"  # DONT leak this. If you move/rename this, make sure it's covered by .gitignore. It's inside the Markdown folder to be a bit more hidden.
gumroad_sales_cache_shelf_life = 24                             # In hours

gumroad_custom_field_labels_name = ["Your Name – Will be displayed in the Acknowledgements if you purchase the 2. or 3. Option"]
gumroad_custom_field_labels_message = ["Your message (Will be displayed next to your name in the Acknowledgements if you purchase the 3. Option)", "Your message – Will be displayed next to your name in the Acknowledgements if you purchase the 3. Option"]
gumroad_custom_field_labels_dont_display = ["Don't publicly display me as a 'Generous Contributor' under 'Acknowledgements'"]

gumroad_product_id_euro = "FP8NisFw09uY8HWTvVMzvg=="
gumroad_product_id_dollar = "OBIdo8o1YTJm3lNvgpQJMQ=="
gumroad_product_ids = [gumroad_product_id_euro, gumroad_product_id_dollar] # 1st is is the € based product (Which we used in the earlier MMF 3 Betas, but which isn't used anymore), 2nd id is $ based product (mmfinappusd)

gumroad_api_base = "https://api.gumroad.com"
gumroad_sales_api = "/v2/sales"
gumroad_date_format = '%Y-%m-%dT%H:%M:%SZ' # T means nothing, Z means UTC+0 | The date strings that the gumroad sales api returns have this format

name_blacklist = ['mail', 'paypal', 'banking', 'beratung', 'macmousefix'] # TODO: Add Iam | When gumroad doesn't provide a name we use part of the email as the display name. We use the part of the email before @, unless it contains one of these substrings, in which case we use the part of the email after @ but with the `.com`, `.de` etc. removed
nbsp = '&nbsp;'  # Non-breaking space. &nbsp; doesn't seem to work on GitHub. (Edit: &nbsp; seems to work on GH now.) Tried '\xa0', too. See https://github.com/github/cmark-gfm/issues/346

repo_name = 'mac-mouse-fix'


#
# Helper
#
def _negotiate_screenshot_locale(preferred_locale, development_locale, translation_progress):
    # Negotiate locale
    #   - Keep in-sync with `testTakeScreenshots_Documentation()`, which generates these screenshots  [Dec 2025]
    #       (There we just use `-[NSBundle localizations]`)
    #   - Also see usage of `babel.negotiate_locale()` [Dec 2025]
    return (preferred_locale  if 
            ((preferred_locale == development_locale) or (translation_progress[preferred_locale]['percentage'] > 0)) else 
                development_locale)

#
# Main
#
def main():
    
    # Helpers
    def mfabort(msg): # Reason to create this: I wasted time in the debugger because I ignored the error somehow – this tries to make error more visible. Maybe I should become smarter. [Dec 2025]
        RED = "\033[91m"
        CLEAR = "\033[0m"
        print(f"{RED}ABORT:{CLEAR} " + msg)
        exit(1)

    # Validate repo
    repo_path = os.path.abspath('./')
    assert os.path.basename(repo_path) == repo_name, f"This script expects to be ran from {repo_name}, was instead run from {os.path.abspath('./')}"

    # Parse args
    parser = argparse.ArgumentParser()
    parser.add_argument("--api-key", default=os.getenv("GUMROAD_API_KEY"), help="Provide a Gumroad API key using the `--api-key` command line argument or by setting the GUMROAD_API_KEY environment variable. You can retrieve your Access Token in the GitHub Secrets or in the Gumroad Settings under Advanced.")
    parser.add_argument("--document"),                                  # We used to get the document through .getenv, too but that can be confusing I think
    parser.add_argument("--no-api", action='store_true')                # no-api option is not as useful anymore now since we have caching to make things fast when testing.
    parser.add_argument("--no-cache-expiration", action='store_true')   # For testing it's annoying to have the cache expire every day [Jul 2025]
    parser.add_argument("--take-screenshots-for-locales", help="Comma-separated list of locales to take screenshots for. Like de,es,ja. Pass 'all' for all locales. Omit to not take screenshots. Invokes `testTakeScreenshots_Documentation` [Sep 2026]. (If you ever make this non-opt-in, also update the GitHub Action (update-acknowledgements.yml) [Sep 2026])")
    parser.add_argument("--recycle-screenshots", action='store_true', help="Use localization screenshots taken during previous runs of the script, if the strings haven't changed [Sep 2026]")

    args = parser.parse_args()

    document_key_search_pattern   = args.document
    gumroad_api_key     = args.api_key
    no_api              = args.no_api
    no_cache_expiration = args.no_cache_expiration

    # Do subthing - take screenshots for the guides
    if args.take_screenshots_for_locales:
        
        temp_dir_persistent = mfutils.get_temp_dir_persistent(repo_path=repo_path)

        screenshot_locales = args.take_screenshots_for_locales.split(',')

        # Handle `all` option - Take screenshots for 'all' locales
        #       Actually, we skip locales for which *all* documents are 0% translated. [Dec 2026]
        #       That's because 0% translated docs link to the English screenshots anyways (See `_negotiate_screenshot_locale` code (below)).
        #       Context/clarification: 
        #           - The screenshot taker script `func testTakeScreenshots_Documentation` generates screenshots for *all* docs, 
        #               while the `_negotiate_screenshot_locale` logic below is per doc, that makes this a bit messy I think [Dec 2026]
        #               - This is only theoretical, though. Currently, only one doc has 
        #                   screenshots: `Support/Guides/CapturedButtonsMMF3.md` - maybe we should just hardcode that knowledge [Dec 2026]
        #           - Because of this complications, the xcstrings-loading and get_translation_progress code is duplicated between this 'which locales for screenshots' codeblock 
        #               and the actual document-generation code below. It was easier for me to write it this way but it causes duplicated code and duplicated processor cycles [Dec 2026]
        #           - If the user passes specific `screenshot_locales` list instead of passing `all`, we don't 
        #               filter out 0% translated locales - I guess because of aformentioned speed concerns. [Dec 2026]
        if screenshot_locales == ['all']:

            # Find project locales
            development_locale, translation_locales = mflocales.find_xcode_project_locales(mflocales.path_to_xcodeproj['mac-mouse-fix'])
            
            # Get list of xcstrings (json) objects for *all* the markdown documents
            all_xcstrings = None
            if 1:
                all_document_keys = mflocales.mainmdp_get_document_keys()
                all_xcstrings_paths = [mflocales.mainmdp_construct_path(document_key, mflocales.mainmdp_DocType.XCSTRINGS) for document_key in all_document_keys]
                all_xcstrings       = [json.loads(Path(p).read_text()) for p in all_xcstrings_paths if Path(p).exists()] # Check .exists() since some of the documents are not translated and don't have xcstrings files.
                                                                                                                         # In the per-docment code below this same filtering is handled with `try:except` [Dec 2026]
                all_xcstrings.append(mflocales.plstrings_get_xcstrings())

            # Get translation progress across all markdown documents
            translation_progress = mflocales.get_localization_progress(all_xcstrings, translation_locales)

            # Assign screenshot_locales to all locales that have at least one markdown doc with some translations
            screenshot_locales = [locale for locale in translation_progress.keys() if translation_progress[locale]['percentage'] > 0.0]

            # Also add 'en'/english (development_locale)
            screenshot_locales.append(development_locale)

        runs = 0
        xcstrings_affecting_screenshots = [mfutils.read_xcstrings_file(p) for 
                                           p in mflocales.find_xcstrings_files('.')] # We could filter out the markdown docs and stuff
                                                                                     # Only the screens of the main app which we're screenshotting need to be included. [Dec 2026]
        for locale in screenshot_locales:
            
            screenshot_dir = f"./Markdown/Media/Autogenerated/{locale}" # Putting everything in an Autogenerated folder, so we don't accidentally delete the manually added stuff. [Sep 2025]

            fingerprint_path = screenshot_dir + '/' + 'fingerprint.txt' # Note: This fingerprint is checked in, not in .gitignore. Guess that makes sense. [Sep 2026]
            fingerprint = mfutils.calculate_xcstrings_fingerprint(xcstrings_affecting_screenshots, locale)
            if args.recycle_screenshots:
                stored_fingerprint = int(Path(fingerprint_path).read_text(), 10) if Path(fingerprint_path).exists() else 0
                if fingerprint == stored_fingerprint: continue

            mfutils.run_xcode_test_runner(
                build_scheme="Localization Screenshot Taker", 
                test_case="Localization Screenshot Taker/LocalizationScreenshotClass/testTakeScreenshots_Documentation", # -only-testing needs the full Target/Class/method path
                cwd=None,
                derived_data_path=mflocales.xcodebuild_derived_data_path(temp_dir_persistent, repo_name='mac-mouse-fix', purpose='test-runner'),
                test_without_building=(runs > 0),
                envvars={
                    "MFENV_SCREENSHOT_LOCALES": locale,
                    "MFENV_SCREENSHOT_OUTPUT_PATHS": ':'.join([
                        # Keep in sync with project structure
                        #     (Paths relative to the project-root)   
                        screenshot_dir + '/' + "CapturedButtons0.jpg",
                        screenshot_dir + '/' + "CapturedButtons1.jpg",
                        screenshot_dir + '/' + "CapturedButtons2.jpg",
                    ])
                }
            )
            runs += 1
            Path(fingerprint_path).write_text(str(fingerprint))

    # Validate --api-key
    if gumroad_api_key == None or len(gumroad_api_key) == 0:
        print("No gumroad api key provided.")
    else:
        print(f"Working with gumroad api key: {gumroad_api_key}")
    
    # Implement --no-cache-expiration
    global gumroad_sales_cache_shelf_life
    if no_cache_expiration:
        gumroad_sales_cache_shelf_life = "no_cache_expiration"

    # Get document keys
    all_document_keys = mflocales.mainmdp_get_document_keys()
    document_keys_helpstr = mfutils.mfdedent(f"""
    [
    - {'\n    - '.join(list(all_document_keys))}
    ]
    Tips:
    - --document arg:
        - Use 
            ./run _buildmd --document '.*'
            to build all the documents
            [Dec 2025]
        - Use 
            ./run _buildmd --document '.*(?<!Acknowledgements\.md)$' 
            to build all documents that don't end with "Acknowledgements.md"
            [Dec 2025]
    - 'Old' documents
        - Docs in the /Old folder should still be built for users of older MMF versions / older macOS versions, we just don't make the effort of translating them. [Dec 2025]
    """)
    
    # Guard --document exists
    document_search_pattern_was_provided = isinstance(document_key_search_pattern, str) and document_key_search_pattern != ''
    if not document_search_pattern_was_provided:
        print(f"No document search pattern provided. Provide one using the '--document' command line argument.\nKnown document keys: {document_keys_helpstr}")
        sys.exit(1)

    # Adjust capitalization of --document
    #   So that the clt arg becomes effectively case-insensitive
    if False:
        for k in document_keys:
            if k.lower() == document_key.lower():
                document_key = k
                break
    
    # Filter documents that match the provided pattern
    document_keys = [k for k in all_document_keys if re.match(document_key_search_pattern, k, flags=re.MULTILINE)]

    # Validate --document
    if len(document_keys) == 0:
        print(f"\nError: Document search pattern '{document_key_search_pattern}' didn't match any of the known document keys: {document_keys_helpstr}")
        sys.exit(1)

    # Log
    print(f"Will generate documents with {len(document_keys)} keys:\n{json.dumps(document_keys, indent=4)}\n\n")

    for document_key in document_keys:

        # Log
        print(f"Generating document: {document_key}")
        
        # Construct paths to .xcstrings file
        xcstrings_path = mflocales.mainmdp_construct_path(document_key, mflocales.mainmdp_DocType.XCSTRINGS)

        # Validate path
        assert os.path.relpath(xcstrings_path, './') not in mflocales.xcstrings_blacklist[repo_name], f"xcstrings_path '{xcstrings_path}' is blacklisted. Blacklist: {mflocales.xcstrings_blacklist}" # Not sure if relpath is necessary here. [Oct 2025]

        # Load xcstrings file as python object
        do_localize: bool
        xcstrings = []
        try:
            with open(xcstrings_path, 'r') as file:
                xcstrings = json.load(file)
                do_localize = True
        except Exception as e:
            # Notes: [Jul 2025]
            #   - If the document *does* have localizable strings but no xcstrings file, our other script syncstrings.py should catch that already, so we're not validating that here
            #   - Creating dummy, empty xcstrings object here. That way we can keep the codepaths largely the same whether or not an xcstrings file exists.
            #       - Currently I think the only processing that is done on non-localized docs is conditional_render_with_jinja_if_blocks() and the `# Insert into template` stuff. And currently I think none of that is used. So maybe we should just return here or sth? I guess that would make things faster.
            #           - Either way, it is nice to have separate folders for all 'input files' which we edit, and another folder for all 'output files' which are user-facing – even if there's no processing done on some of the files.
            print(f"Error reading xcstrings file at '{xcstrings_path}'. We assume this means the document is only in the development_language (English) and doesn't need to be localized.")
            xcstrings = json.loads(mflocales.fresh_xcstrings_content(development_locale="en"))
            do_localize = False
        
        # Remove index-prefixes from keys inside xcstrings obj (e.g. 003:some.key -> some.key)
        for key in list(xcstrings['strings'].keys()):

            key_without_index = mflocales.remove_index_prefix_from_key(key)

            xcstrings['strings'][key_without_index] = xcstrings['strings'][key]
            del xcstrings['strings'][key]

        # Find locales
        development_locale, translation_locales = mflocales.find_xcode_project_locales(mflocales.path_to_xcodeproj['mac-mouse-fix'])
        if not do_localize: 
            translation_locales = []
        
        # Get translation progress
        translation_progress = mflocales.get_localization_progress(
            [
                xcstrings, 
                mflocales.plstrings_get_xcstrings() # [Aug 2025] If some plstrings are not localized, the localization progress of *all* documents will be lowered – even if they don't use that plstring. This is slightly incorrect but ok I think. (Since the goal is mainly to inform people that there are missing translations in their language and that they can help – so even if this *exact* document they're looking at doesn't have missing localizations it's not too bad.)
            ], 
            translation_locales
        )
        
        # Compile locales
        iterated_locales = translation_locales.copy() 
        iterated_locales.append(development_locale)
        
        # Sort locales
        #   Don't sort these while iterating - will lead to bugs
        iterated_locales = mflocales.sorted_locales(iterated_locales, development_locale)
        
        # Iterate locales
        for locale in iterated_locales:

            # NOTE: Not skipping locales with 0% translation_progress, because: [Dec 2025]
            #   - That would break our redirect.macmousefix.com links, I think.
            #   - We can encourage users to add missing translations (See show_localization_progress)

            # Get document root
            #   The folder that the output files for this locale go into
            if False: document_root = get_destination_root(locale, development_locale)
            
            # Get document subpath
            if False: document_subpath = document_key_to_filename_map[document_key]
            
            # Get src and dst paths
            template_path    = mflocales.mainmdp_construct_path(document_key, mflocales.mainmdp_DocType.TEMPLATE)
            destination_path = mflocales.mainmdp_construct_path(document_key, mflocales.mainmdp_DocType.COMPILED_DOC, locale, development_locale)
            
            # Load template
            template = ""
            with open(template_path, ) as f:
                template = f.read()

            # Determine show_localization_progress
            #   Using show_localization_progress, we hide the note about the localization progress in case the locale is 100% translated. This follows the logic we use for showing the localization progress on the MMF Website.
            show_localization_progress = (locale != development_locale) and (translation_progress[locale]['percentage'] < 1.0)

            # Determine use_rtl_layout
            use_rtl_layout = (locale.split('-')[0] in rtl_languages) and (translation_progress[locale]['percentage'] > 0.0)
            
            if False: # [Aug 2025] Jinja conditional rendering is no longer used. See note inside conditional_render_with_jinja_if_blocks()
                
                # Do conditional rendering
                #   - In the template md files we can wrap sections in `{% if <some condition> %}` and `{% endif %}` (we also call these 'jinja-style if-blocks') to render the section only in case <some condition> is set to `True` in the render_condition_dict.
                render_condition_dict = {
                    'show_localization_progress': show_localization_progress,
                }
                template = mfutils.conditional_render_with_jinja_if_blocks(template, render_condition_dict)

            # Log
            print(mfutils.mfdedent('''
                buildmd.py: Inserting translations into template at path {}
                                using xcstrings file at path {}...
            '''.format(template_path, xcstrings_path)))

            # Decare loop state
            missing_translations = []

            # Translate the template
            for st in mflocales.get_localizable_strings_from_markdown(template):

                # Get the translated value
                translation, best_locale = mflocales.get_translation(xcstrings, st.key, locale)

                # Log
                print(f"buildmd.py: Inserting translations for locale '{locale}' (best_locale: '{best_locale}'), key '{st.key}'")

                # 'Postprocess'
                translation = mflocales.postprocess_translated_ui_string(translation, template_ui_string=st.value)
                
                # URL-encode shields.io badge label [Dec 2026]
                #   Opus 5.5 explanation: GitHub proxies images through camo.githubusercontent.com, which fails to fetch URLs containing raw non-ASCII characters [Dec 2026]
                if st.key == "intro.downloads-badge-label":
                    translation = urllib.parse.quote(translation)
                    if locale == 'ar':           # The shields.io badge doesn't render Arabic right, so we use English 'Downloads' instead [Dec 2026]
                        translation = st.value

                # Log
                if best_locale != locale:
                    missing_translations.append({ "key": st.key, "best_locale": best_locale })
                
                # Insert translation into template
                template = template.replace(st.full_match, translation)
            
            # Log missing translations
            if len(missing_translations) > 0:
                s = ',\n'.join(list(map(lambda t: f"{t['key']} -> {t['best_locale']}", missing_translations)))
                print(f"buildmd.py: Used fallbacks for some strings since they weren't available in {locale}:\n{s}\n")

            # Log
            print(f'buildmd.py: Inserting generated strings into template at {template_path}...')
            
            # Insert into template
            
            if (1): # Insert document names
                template = insert_docnames(template, locale)

            if (1):
                template = insert_guide_footer(template, locale)

            template = insert_root_paths(template, destination_path, locale, development_locale) # [Aug 2025] Should this be outside `if do_localize`? I guess having a reference to the repo-root is also helpful to keep links working in case we move the English document.
            if do_localize:
                template = insert_locale_stuff(template, document_key, locale, development_locale, iterated_locales, translation_progress, show_localization_progress)

            template = insert_rtl_stuff(template, use_rtl_layout) # Opus 5.5: Outside `if do_localize` so the placeholders also get removed from English-only docs.

            if document_key == "Readme.md":
                pass
            elif document_key == "Acknowledgements.md":
                template = insert_acknowledgements(template, locale, gumroad_api_key, gumroad_sales_cache_file, gumroad_sales_cache_shelf_life, no_api)
            elif document_key == "Support/Guides/CapturedButtonsMMF3.md": 
                screenshot_locale = _negotiate_screenshot_locale(preferred_locale = locale, development_locale = development_locale, translation_progress = translation_progress)
                template = insert_capture_guide_screenshots(template, destination_path, screenshot_locale)
            else:
                print(f"Inserting into not-explicitly-handled document template with key '{document_key}'")

            # Strip HTML comments
            #   Opus 5.5: [Dec 2026] Comments at the start of a line end markdown lists, which broke insert_rtl_stuff() fix.
            #   Note: (Opus 5.5) [Dec 2026] Doing this after insert_guide_footer(), since that seeds its random choice with the template text. (Stripping earlier would change which footer variant each guide gets.)
            template = re.sub(r'<!--.*?-->', '', template, flags=re.DOTALL)

            # Validate that template is completely filled out
            #   Note: Having this crash might be annoying for writing documents. If there's an issue we have to understand these weird errors instead of just seeing the problems in the resulting document.
            unresolved_format_specifiers = []
            try:
                template_parse_result = list(string.Formatter().parse(template)) # Returns tuples of the form (literal_text, field_name, format_spec, conversion)       || Notes on this API: (because the source comments are dogwater) The literal_text of each tuple concatenated seems to result in the input string. Except for format specifiers which are removed from the literal_text and stored in the format_spec field. I don't know why or where the literal_text is split (aside from the format specifier splits) -> Just ignore everything except for the format_spec field (tup[1]).
                unresolved_format_specifiers = [tup[1] for tup in template_parse_result if tup[1] is not None]
            except Exception as e:
                # Debug-printing
                # [Jul 2025] `string.Formatter().parse()` will throw parsing errors if there are mismatched unescaped '{' / '}' characters. However, it won't tell you _where_ the mismatch occurred, so we do some additional printing here to help debugging.
                diagnostic_str = ""
                if (1):
                    index_unescaped_open  = re.search(r'[^\{]\{[^\{]', template)
                    index_unescaped_close = re.search(r'[^\}]\}[^\}]', template)
                    if index_unescaped_open:  diagnostic_str = f"Unescaped '{{' found here: \n\"\n{mfutils.add_indent(template[index_unescaped_open.start() -100: index_unescaped_open.start() +100])}\n\"\n"
                    if index_unescaped_close: diagnostic_str = f"Unescaped '}}' found here: \n\"\n{mfutils.add_indent(template[index_unescaped_close.start()-100: index_unescaped_close.start()+100])}\n\"\n"
                mfabort(mfutils.mfdedent(f"""
                    Exception while formatting: {e}
                    {diagnostic_str}
                """))
            
            if len(unresolved_format_specifiers):
                
                # Prepare debug output
                CTX_SIZE = 50
                ctx = ''.join(['Context for 1. unresolved fmtspec:\n\n...' + template[
                    max(0,             template.index(f"{{{fmtspec}}}") - CTX_SIZE) : 
                    min(len(template), template.index(f"{{{fmtspec}}}") + len(f"{{{fmtspec}}}") + CTX_SIZE)
                ] + '...\n' for fmtspec in unresolved_format_specifiers])

                # Abort
                mfabort(mfutils.mfdedent(f"""
                    Something went wrong. Template at '{template_path}' still has format specifier(s) after inserting: {[f'{{{fmtspec}}}' for fmtspec in unresolved_format_specifiers]}
                        (destination_path: {destination_path})
                        (xcstrings_path: {xcstrings_path})")
                    
                    Context:
                """) + ctx)

            # Add comment to the top of the document which says that it is autogenerated
            template = "<!--\nTHIS FILE IS AUTOMATICALLY GENERATED - EDITS WILL BE OVERRIDDEN\n-->\n" + template
            
            # Create path
            destination_dir = os.path.dirname(destination_path)
            if len(destination_dir) > 0:
                os.makedirs(os.path.dirname(destination_path), exist_ok=True)
            
            # Write filled-out template
            with open(destination_path, mode="w") as f:
                f.write(template)
            
            # Log
            print('Wrote result to {}'.format(destination_path))

# 
# Template inserters 
#

sales_data_cache = None # This cache is used for different language version of the acknowledgements document. Now that we massively sped up getting all the sales through the gumroad_sales_cache.json file, this isn't really necessary anymore. But it doesn't hurt.

def insert_acknowledgements(template, locale_str, gumroad_api_key, cache_file, cache_shelf_life, no_api):
    
    global sales_data_cache
    
    all_sales_count = None
    generous_sales = None
    very_generous_sales = None
    
    if sales_data_cache != None:
        
        #
        # Load from cache
        #
        
        all_sales_count = sales_data_cache['all_sales_count']
        generous_sales = sales_data_cache['generous_sales']
        very_generous_sales = sales_data_cache['very_generous_sales']
        
    else: 
        
        #
        # Load from scratch and store in cache
        #
    
        sales = get_latest_sales(cache_file, cache_shelf_life, gumroad_api_key, gumroad_api_base, gumroad_sales_api, gumroad_product_ids, no_api)
        
        # Experiment: Analyze license keys and how many times they have been activated
        #   
        #   (This code doesn't really belong here at all. TODO: Move the code somewhere else. We might want to extract the loading-of-gumroad-sales into a separate python module or whatever it's called so we can reuse it outside of markdown_generator.py)
        # 
        #   Results: (09.05.2024) (This is not 100% accurate, I think we missed a few licenses and we only used the USD listing, not the older EUR listing. But these numbers describe the activations of the vast majority of bought licenses I think)
        #   - Number of licenses that have been activated 0 times: 90
        #   - Number of licenses that have been activated 1 time: 5910
        #   - Number of licenses that have been activated 2 times: 307
        #   - Number of licenses that have been activated 3 times: 39
        #   - Number of licenses that have been activated 4 times: 7
        #   - Number of licenses that have been activated 5 times: 4
        #   - Number of licenses that have been activated 6 times: 1
        #   - Number of licenses that have been activated 7 times: 1
        #   - Number of licenses that have been activated 8 times: 1
        #   - Number of licenses that have been activated 9 times: 1
        #
        #   -> We can see that so far, no license seems to have been publicly shared in a way that matters. This might mean it's okay to turn off some anti piracy measures that we currently implement. See this mail (message:<C7DE5F1A-CDED-47B6-BCAC-5CB40DF22DE3@gmail.com>) for more discussion.

        if False:
            all_license_keys = []
            uses_distribution = {} # Keys are a number of activations, and the value is how many license keys have been activated <key> many times.
            start_index = 3934
            
            for i in range(start_index, len(sales)):
                
                sale = sales[i]
                
                product_id = sale['product_id']
                license_key = sale['license_key']
                
                print(f"Getting license key info no {i}/{len(sales)}. prod id: {product_id}, license_key: {license_key}.")
                
                if i % 5 == 0:
                    print(f"Uses distribution so far:\n{uses_distribution}")
                
                response = None
                while True:
                    
                    r = requests.post(
                    gumroad_api_base + "/v2/licenses/verify", 
                    headers={
                        'Content-Type': 'application/x-www-form-urlencoded'
                    },
                    params={
                        'product_id': product_id,
                        'license_key': license_key,
                        'increment_uses_count': "false", # Important!!! Don't mess up ppls usage count
                    })
                    if r.status_code == 200:
                        response = r
                        break
                    print(f"License key request failed with code {r.status_code}. Retrying.")
                
                response_dict = response.json()
                
                if 'success' in response_dict and 'uses' in response_dict:
                    all_license_keys.append(response_dict)
                    old_uses_count = uses_distribution.get(response_dict['uses'], 0)
                    uses_distribution[response_dict['uses']] = old_uses_count + 1
                            
            all_license_keys.sort(key='uses')
            print('All license keys sorted by number of uses:')
            pprint(all_license_keys)
        
        # Premature return
        #   This happens e.g. if the no_api option is set and there is also no cache.
        if len(sales) == 0:
            template = template.replace('{very_generous}', 'NO_DATA').replace('{generous}', 'NO_DATA').replace('{sales_count}', 'NO_DATA')
            return template
        
        # Record all sales count
        
        all_sales_count = len(sales)
        
        # Log
        
        print('Filtering sales...')
        
        # Filter people who don't want to be displayed
        
        print('')
        sales = list(filter(wants_display, sales))
        print('')
        
        # Filter generous and very generous
        generous_sales = list(filter(is_generous, sales))
        very_generous_sales = list(filter(is_very_generous, sales))
    
        # Create cache and store in cache
        sales_data_cache = dict()
        sales_data_cache['all_sales_count'] = all_sales_count
        sales_data_cache['generous_sales'] = generous_sales
        sales_data_cache['very_generous_sales'] = very_generous_sales
    
    # Log
    print('Compiling generous contributor strings...')
    
    # Round sales count
    all_sales_count_rounded = round_to_multiple(all_sales_count, sales_count_rounder, math.floor)
    assert all_sales_count_rounded <= all_sales_count
    all_sales_count_rounded = str(all_sales_count_rounded) if all_sales_count_rounded == all_sales_count else f"{all_sales_count_rounded}+"
    
    # Generate generous markdown
    
    generous_string = ''
    first_iteration = True
    for sale in generous_sales:
        
        if not first_iteration:
            generous_string += nbsp + ' ' # nbsp + '| '
        first_iteration = False
        
        generous_string += display_name(sale)

    # Generate very generous markdown
        
    very_generous_string = ''
    
    last_month = None
    first_iteration = True
    
    for sale in very_generous_sales:
        date_string = sale['created_at']
        date = datetime.datetime.strptime(date_string, gumroad_date_format)
        if date == None:
            print('Couldnt extract date from string {}'.format(date_string))
            exit(1)
        
        if date.month != last_month:
            
            last_month = date.month
            
            if not first_iteration:
                very_generous_string += '\n\n'
            first_iteration = False
            
            locale = babel.Locale.parse(locale_str, sep='-')
            very_generous_string += '**{}**\n'.format(babel.dates.format_datetime(datetime=date, format='LLLL yyyy', locale=locale)) # See https://babel.pocoo.org/en/latest/dates.html and https://babel.pocoo.org/en/latest/api/dates.html#babel.dates.format_datetime.
        
        name = display_name(sale)
        message = user_message(sale, name)
        
        if len(message) > 0:
            very_generous_string += '\n- ' + name + f' - "{message}"'
        else:
            very_generous_string += '\n- ' + name
    
    # Log
    print('\nGenerous string:\n\n{}\n'.format(generous_string))
    print('Very Generous string:\n\n{}\n'.format(very_generous_string))
    
    print('Inserting into template:\n\n{}\n'.format(template))
    
    # Insert into template
    # str.format forces us to replace all the template placeholders at once, which we don't want, so we use str.replace
    
    # template = template.format(very_generous=very_generous_string, generous=generous_string, sales_count=all_sales_count)
    template = template.replace('{very_generous}', very_generous_string).replace('{generous}', generous_string).replace('{sales_count}', all_sales_count_rounded)
    
    # Return
    return template

def insert_capture_guide_screenshots(template, destination_path: str, locale):

    # Construct image paths
    repo_root = mflocales.mainmdp_path_to_repo_root(destination_path)
    src0 = f'{repo_root}Markdown/Media/Autogenerated/{locale}/CapturedButtons0.jpg'
    src1 = f'{repo_root}Markdown/Media/Autogenerated/{locale}/CapturedButtons1.jpg'
    src2 = f'{repo_root}Markdown/Media/Autogenerated/{locale}/CapturedButtons2.jpg'

    # Validate image paths
    for src in [src0, src1, src2]:
        abspath = (Path(destination_path) / '..' / src).resolve() # Markdown links are relative to enclosing folder, not the file itself, so we insert extra '..' [Oct 2026]
        assert abspath.exists(), f"Inserting image with path '{src}' into '{destination_path}', but the image doesn't exist at abspath '{abspath}'. (Run again with `[--recycle-screenshots] --take-screenshots-for-locales ...` [Oct 2026])"

    # Insert into template
    template = template.replace('{screenshot_0}', f'<img height=200 src="{src0}">')
    template = template.replace('{screenshot_1}', f'<img width=600  src="{src1}">')
    template = template.replace('{screenshot_2}', f'<img width=600  src="{src2}">')

    # Return
    return template

def insert_locale_stuff(template: str, document_key: str, locale: str, development_locale: str, locales: list[str], translation_progress: dict, show_localization_progress: bool):

    # Gather info
    current_language = mflocales.locale_to_language_name(locale, destination_locale_str=locale, include_flag=True) # Note: Maybe rename current_language to locale_name?

    # Create and insert locale picker
    if (1):

        # Define template
        locale_picker_template = mfutils.mfdedent("""
            <details>
            <summary>󠁧󠁿{current_language}</summary>
            
            {language_list}
              {help_translate}
            </details>
        """)

        # Process `locale`
        language_name = f'{mflocales.locale_to_language_name(locale, locale, True)}'
        
        # Filter locales
        #   Note: We filter out locales from the locale picker whose progress is under show_locale_threshold. This follows the logic we use for the LocalePicker on the MMF website. See usage of `showLocaleThreshold` in the MMF Website.
        locales = list(filter(lambda l: (l == development_locale) or (l == locale) or (translation_progress[l]['percentage'] > show_locale_threshold), locales))

        # Generate language list ui string
        ui_language_list = ''
        for i, locale2 in enumerate(locales):
            
            is_last = i == len(locales) - 1
            
            language_name2 = f'{mflocales.locale_to_language_name(locale2, locale2, True)}'
            
            # Create relative path from the location of the `language_dict` document to the `language_dict2` document. This relative path works as a link. See https://github.blog/2013-01-31-relative-links-in-markup-files/
            path = mflocales.mainmdp_construct_path(document_key, mflocales.mainmdp_DocType.COMPILED_DOC, locale, development_locale)
            path2 = mflocales.mainmdp_construct_path(document_key, mflocales.mainmdp_DocType.COMPILED_DOC, locale2, development_locale)
            root_path = mflocales.mainmdp_path_to_repo_root(path)
            relative_path = root_path + path2
            link = urllib.parse.quote(relative_path) # This percent encodes spaces and others chars which is necessary
            
            ui_language_list += '  '
            
            if language_name == language_name2:
                ui_language_list += f'**{language_name2}**'
            else:
                ui_language_list += f'[{language_name2}]({link})'
            
            ui_language_list += '\\'
            if not is_last: 
                ui_language_list += '\n'
            
        # Log    
        print(f'\nLanguage picker language list generated for language "{language_name}":\n{ui_language_list}\n')
        
        # Insert into template
        #   Note: Why are we using .replace() instead of .format()? ... I think it's because .format() errors, if you don't replace *all* the format specifiers at once.
        
        locale_picker_template = locale_picker_template.replace('{help_translate}',   mflocales.plstrings_get_postprocessed_translation('localization.translate-prompt', locale))
        locale_picker_template = locale_picker_template.replace('{language_list}',    ui_language_list)
        locale_picker_template = locale_picker_template.replace('{current_language}', current_language)

        # Prepend locale picker
        template = locale_picker_template + '\n\n' + template

    # Insert localization progress banner
    if show_localization_progress:

        # Define template
        #   Notes: 
        #   - Having an empty line after <td> lets us use md syntax inside the HTML block. 
        #   - There needs to be no linebreak before </td> to avoid excessive whitespace.
        localization_progress_template = mfutils.mfdedent(r"""
            <table align="center"><td align="center">

            {localization_progress_message}</td></table>
        """)

        # Gather info
        localization_progress_str = '100%' if (locale == development_locale) else (str(int(100 * translation_progress[locale]['percentage'])) + '%')

        # Insert into template
        localization_progress_template = localization_progress_template.replace('{localization_progress_message}',  mflocales.plstrings_get_postprocessed_translation('localization.progress-message', locale))
        localization_progress_template = localization_progress_template.replace('{localization_progress}',          localization_progress_str)
        localization_progress_template = localization_progress_template.replace('{current_language}',               current_language)

        # Prepend localization progress
        template = localization_progress_template + '\n\n' + template

    # Insert locale_code
    #   (Used for redirect.macmousefix.com urls [Aug 2025])
    if (1):
        template = template.replace('{locale_code}', locale)

    # Insert English-only tags
    #   [Aug 2025] 
    #       - Marks links to documents that are only available in English (and not the current language that the user is looking at). 
    #       - `🇬🇧 English` matches the locale picker.
    #       - Only used in Help.md.
    #   Improvement Ideas: [Aug 2025]
    #       'Nur auf Englisch' might feel more natural and clear than just '🇬🇧 English', but that would have to be a conditional, localizable string.
    #           I thought about how to best implement conditional, localizable strings: 
    #               - We could define the localizable string outside the template in plstrings
    #                   -> This would be easy to implement but would make the strings a bit disjointed for localizers, since all the plstrings show up in a separate .xcstrings file.
    #               - We could add the jinja {% if <condition> %} syntax into the template. (See conditional_render_with_jinja_if_blocks())
    #                   Then we could either 
    #                       - Make smaller localizable strings to put the jinja syntax outside of them, so localizers don't have to deal with them.
    #                       - Put the jinja syntax inside the localizable strings
    #                           but then either 
    #                               - localizers would have to write jinja syntax (which looks scary but might not be too hard to get right if they're already used to writing {python_format_specifiers} I think?)
    #                               - Split one localizable string with a conditional into 2 localizable strings in the .xcstrings files, and just have the localizer specify where the substring is inserted via {format_specifier}
    #                                   -> This would be quite smooth for localizers, but feels like it might complicate the implementation a lot (haven't thought about it very much).

    if (1):
        if locale != 'en':  template = template.replace('{only_in_english}', '`🇬🇧 English`')
        else:               template = template.replace('{only_in_english}', '')

    # Return
    return template

def insert_rtl_stuff(template: str, use_rtl_layout: bool) -> str:

    # To get an RTL language (like Arabic) to display properly in markdown document on GitHub we need to do the following: [Dec 2026]
    if (1):
        # 1. Wrap in `<div dir="rtl">`
        #   Explantion (by Opus 5.5): Makes elements that don't determine their own direction RTL (e.g. the <summary> of the locale picker). [Dec 2026]
        if use_rtl_layout:
            template = '<div dir="rtl">\n\n' + template + '\n\n</div>\n' # Opus 5.5: The blank lines are necessary so GitHub still renders the markdown inside the <div>.

        # 2. Add &rlm; character at the start of 'loose' md lists
        #   Explanation: HTML elments take their layout direction from the first character in a child element without a 'dir' HTML attribute. 
        #       Loose markdown lists (ones with blank lines between the items) only have children with 'dir' attributes, usually, 
        #       so we do the following hack: 
        #       We insert an (invisible) <rp> element start of the loose list and fill it with a &rlm; (invisible rtl character). 
        #       Now the list becomes rtl, without affecting the visual layout.
        #   Credits: Opus 5.5

        def rpstr(indent): return f"<rp>\n{indent*' '}&rlm;</rp>\n\n{indent*' '}" # The \n and indents are important to make <rp> a block element or something. Ask Claude [Dec 2026]
        template = template.replace('{list_start_2}', rpstr(indent=2) if use_rtl_layout else '') # For `- ` lists (2-space indent)
        template = template.replace('{list_start_3}', rpstr(indent=3) if use_rtl_layout else '') # For `1. ` lists (3-space indent) || Note: Auto-detecting the indent might less fragile [Dec 2026] || Note2: We use simple name `list_start_3` since translators have to type this [Dec 2026]

        # 3. Add &rlm; at the start of each paragraph that starts with latin (ltr) character -> To have that paragraph be rtl.
        #   We do this by having Opus edit the .xcstrings files directly to insert &rlm; in the (few) necessary places [Oct 2026]

    return template

def insert_root_paths(template, path, locale, development_locale):
        
    # Notes: 
    # - Abstracting the "document_root" out makes it easy to link between markdown documents of the same language.
    #   For example, you can just `[link]({document_root}Acknowledgements.md)` to link to the acknowledgements file in the same language as the current document.
    # - Abstracting the "repo_root" makes it easy to link to any files in the repo, no matter where the compiled document ends up.
        
    # Extract info from language_dict
        
    # path = os.path.join(document_root, document_subpath, '') # The '' at the end makes it end with a separator `/`
    repo_root = mflocales.mainmdp_path_to_repo_root(path)
    language_root = mflocales.mainmdp_path_to_compiled_doc_root(path, locale, development_locale)
    
    template = template.replace('{repo_root}', repo_root)
    template = template.replace('{language_root}', language_root) # Maybe rename to 'locale_root'? We try to use 'locale' consistently in the python scripts now (as of 07.09.2024, see mflocales.py discussion)
    
    return template

def insert_docnames(template: str, locale: str) -> str:
    
    # [Aug 2025] Discussion: Is this abstraction worth it?
    #       Pro: 
    #           - Alleviates the localizers from having to keep docnames in-sync across different markdown documents.
    #           - Alleviates the localizers from having to think about which docnames should be localized, and which left in English. 
    #               (Not sure this would actually be a problem, in practise – the {only_in_english} tags should make it more clear.)
    #               (We could write localizer hints, would that be hard? Would we forget to add those hints if we add stuff in the future?)
    #       Con: 
    #           - Format specifiers are a bit hard-to-type for localizers. (Update: simplified them a bit)
    #           - When the website or app refers to one of these documents, localizers will still have to keep that in-sync. So not having the {docname} abstraction would be more consistent and give a chance to 'practise' the docnames or somthing?
    #               - But the outside sources would probably only ever link to Readme.md, Acknowledgements.md, and maybe Support.md – all of these should be relatively easier to translate, while the other support docs may link between each other (But currently, there's only 1 – the 'Captured Buttons' Guide) ... Not sure this makes sense.
    #           - Extra abstraction layer. Less transparent for localizers.
    #               - But I think it's not super important for localizers to be 100% certain which document we're linking out to, to translate the surrounding text – I might be wrong.
    
    # [Aug 2025] Only used by Support.md
    #   - [ ] TODO: Make other documents use this (?)

    template = template.replace('{docname_readme}',                         mflocales.plstrings_get_postprocessed_translation('docname.readme', locale))            # [Aug 3 2025] Very rarely used – usually we say stuff like 'Check out the [Q&A]()' and that will link to the Readme, but we won't mention the Readme by name.
    template = template.replace('{docname_acknowledgements}',               mflocales.plstrings_get_postprocessed_translation('docname.acknowledgements', locale))  # [Aug 3 2025] Not using this, since it's usually grammatically embedded with 'the' ('Check out the Acknowledgements'). It also appears in alternate form as "🙌 Acknowledgements"
    template = template.replace('{docname_support}',                        mflocales.plstrings_get_postprocessed_translation('docname.support', locale))           # [Aug 3 2025] Never linked-to from another doc. 
    
    # Guides
    template = template.replace('{docname_captured_buttons_mmf3}',          mflocales.plstrings_get_postprocessed_translation('docname.captured-buttons', locale))  # [Aug 3 2025] Used in Support.md (like all the guides) and maybe the mmf2 captured buttons guide.
    template = template.replace('{docname_captured_scroll_wheels}',         mflocales.plstrings_get_postprocessed_translation('docname.captured-scroll-wheels', locale)) # Added [Sep 9 2025] 
    template = template.replace('{docname_captured_buttons_mmf2}',          'Captured Mouse Buttons')                                                               # [Aug 3 2025] Only linked-to from Support.md
    template = template.replace('{docname_enabling}',                       'Enabling Mac Mouse Fix')                                                               # [Aug 3 2025] Only linked-to from Support.md
    template = template.replace('{docname_ax_access}',                      'Granting Accessibility Access')                                                        # [Aug 3 2025] Only linked-to from Support.md
    template = template.replace('{docname_opening}',                        'Opening Mac Mouse Fix & Malware Messages')                                             # [Aug 3 2025] Only linked-to from Support.md

    return template

def insert_guide_footer(template: str, locale: str): 

    """

    Footers we used when the guides still lived in GitHub Discussions:

        Enabling.md:
            I hope this helps! If you have any further questions or suggestions, let me know in a comment below.

            *This guide was written with the help of ChatGPT.*

        All the other docs: (With very slight variation)
            I hope this helped you! If you have any questions you can:
            - Write a comment down below
            - [Open a new GitHub Discussion](https://github.com/noah-nuebling/mac-mouse-fix/discussions)
            - [Send me an Email](mailto:noah.n.public@gmail.com?)
            - Please note that I get many emails and I don't have that much time, so I might take a long time to respond

            General feedback and improvement ideas for this guide are also very welcome of course!
    """

    """
    Note: [Aug 2025] In Support.md, we use a different variation for the 'still have questions' link:
        ```
        ## Kontakt

        Noch Fragen? [Klicke hier](https://redirect.macmousefix.com/?locale=de&target=mmf-support-still-have-questions).
        ```
        I'm not sure why, but I think it works better there
    """

    # Random seed
    #   To prevent git churn due to random changes when re-building the docs with `./run _buildmd`
    random.seed(template+locale)

    template = template.replace('{guide_footer}', 
        mfutils.mfdedent(r"""
            
            <br>

            <table align="center">
            <td>

            {hope_it_helped}</td>
            <td>

            {still_have_questions}</td>
            </table>
        """)
        .format(
            hope_it_helped=mflocales.plstrings_get_postprocessed_translation(f"guide.footer.hope-it-helped.{random.randint(1, 3)}", locale),
            still_have_questions=mflocales.plstrings_get_postprocessed_translation('guide.footer.still-have-questions', locale)
        )
        .format(
            locale_code=locale, # [Aug 2025] Hack? Do this here to prevent rendering error, since rest of the code doesn't expect English-only docs to contain {locale_code}.
        )
    )

    return template

# 
# Particle generators
#

 
def display_name(sale):
    
    name = ''
    
    # Get user-provided name field
    name = gumroad_custom_field_content(sale, gumroad_custom_field_labels_name)
    if name == None: name = ''

    # Fall back to full_name field
    if name == '':
        if 'full_name' in sale:
            name = sale['full_name']
    
    # Fall back to email-based heuristic
    if name == '':
        
        # Get email
        email = ''
        if 'email' in sale:
            email = sale['email']
        elif 'purchase_email' in sale:
            email = sale['purchase_email']
        else:
            sys.exit(1)
        
        # Split email
        n1, _, n2 = email.partition('@')
        
        # Remove plus addressing
        n1, _, _ = n1.partition('+')
        
        # Check blacklist
        use_n1 = True
        for non_name in name_blacklist:
            if non_name in n1:
                use_n1 = False
                break
        
        if use_n1:
            name = n1
        else:
            name = n2.partition('.')[0] # In a case like gm.ail.com, we want gm.ail, but this will just return gm. But should be good enough. Edit: Why would we display the users name as 'gmail'? Why not just 'A friendly user' at that point? I guess because some ppl have me@noah.nuebling.com addresses?

    # Replace weird separators with spaces
    for char in '._-–—+':
        name = name.replace(char, ' ')

    # Correct case
    #   The full_name field is sometimes in all caps and the email based heuristic returns all lower-case
    name = name.title()
    
    # Prepend flag
    flag = emoji_flag(sale)
    if flag != '':
        name = flag + ' ' + name

    # Escape special characters
    name = escape_user_generated(name)
    
    # Normalize whitespace
    name = normalize_whitespace_for_user_generated(name)
    
    # Special requests & rules
    #   Note: [Jul 2025] Update: We used to use ppls email here (in mac-mouse-fix > markdown_generator.py and in mac-mouse-fix-scripts > _buildmd.py). Don't do that anymore and look into rewriting git history if someone complains.
    if   name == "🇩🇪 Aayam Khadka":                             name = "🇳🇵 Aayam Khadka"      # [Aug 2025] Requested Nepal's flag in the message
    elif name == "🇺🇦 Github Com/Alex Danilenko":                name = "🇺🇦 Alex Danilenko"    # [Aug 2025]
    elif name == "🇦🇺 Haodi Wang":                               name = "🇨🇳 Haodi Wang"        # Requested to use Chinese flag
    elif name == "🇮🇱 Rawad Aboud":                              name = "🇵🇸 Rawad Aboud"       # Gumroad api says he's from IL-TA (Tel Aviv, Israel), but he's Palestinian. See [this mail](message:<8C5D64EE-447A-4A65-89A4-27F99115C986@icloud.com>)
    elif name == "🇦🇺 Zetaloop (//Change Country To China Plz)": name = "🇨🇳 Zetaloop"

    # Replace all spaces with non-breaking spaces
    name = name.replace(' ', nbsp)
    
    return name
 
def emoji_flag(sale):
    
    # TODO: Move this to shared/ (Also why are we using pycountry instead of babel as we do everywhere else?)
    
    # Get country code
    country_code = sale.get('country_iso2', '')
    
    # pycountry-based fallback for determining country code
    #   Notes: Does the country code ever need a fallback? Edit: Yes, apparently for Taiwan.
    if country_code == '': 
    
        country_name = sale.get('country', '')
                
        pycountry_object = pycountry.countries.get(name=country_name)
        if pycountry_object:
            country_code = pycountry_object.alpha_2
        
        if country_code == '':
            
            # Fallback for Taiwan
            #   Note: I don't want to take a political stance or make either China or the USA angry with this. I only have a vague idea about the political issue and have no stance on it. I wrote this code so the script doesn't crash, if you can think of a better solution, please let me know.
            if country_name == 'Taiwan':
                country_code = "TW"
            
    
    if country_code == '':
        return ''
    
    result = ''
    for c in country_code.upper():
        result += chr(ord(c) + 127397)
    return result
 
def is_generous(sale):
    
    sale_pid = sale['product_id']
    
    if sale_pid == gumroad_product_id_euro:
        if sale['variants_and_quantity'] == '(2. Option)': 
            return True
        if sale['formatted_display_price'] == '€5': # Commenting this out doesn't change the results. Not sure why we wrote this - maybe the "variants_and_quantity" value used to be different from (2. Option) for a period?
            return True
    elif sale_pid == gumroad_product_id_dollar:
        if sale['variants_and_quantity'] == '(2. Option)':
            return True
    else:
        assert False
    
    return False
 
def is_very_generous(sale):
    
    sale_pid = sale['product_id']
    
    if sale_pid == gumroad_product_id_euro:
        if sale['variants_and_quantity'] == '(3. Option)':
            return True
        if sale['formatted_display_price'] == '€10': # Commenting this out doesn't change the results
            return True
    elif sale_pid == gumroad_product_id_dollar:
        if sale['variants_and_quantity'] == '(3. Option)':
            return True
    else:
        assert False
        
    return False
        
def wants_display(sale):
    
    # Declare result
    result = True
    
    while True: # This is a goto statement, not a loop
        
        # 
        # Special requests & rules
        #

        name = display_name(sale).replace(nbsp, ' ') # We should perhaps cache access to the display_name() and user_message(), since we calculcate it several times for each sale. But seems fast enough for now. And makes for easier code.
        message = user_message(sale, name)
        
        if name == "🇺🇸 Please Don'T Put Me In The Acknowledgements":
            result = False
            break
        
        # 
        # "Don't display" checkbox    
        #
        
        dont_display_checkbox_is_checked = gumroad_custom_field_content(sale, gumroad_custom_field_labels_dont_display)
        if dont_display_checkbox_is_checked == None: dont_display_checkbox_is_checked = False
        if dont_display_checkbox_is_checked:
            result = False
            break
        
        #
        # Break
        #
        #   (This is a goto statement, not a loop)
        
        break

    # Log
    if result == False:
        print("{} payed {} and does not want to be displayed".format(display_name(sale), sale['formatted_display_price']))
    
    # Return
    return result

def user_message(sale, name):
    
    # Notes:
    # - At the time of writing, the name that is being passed in contains &nbsp; chars instead of normal spaces.
    
    # Get raw message from sale data
    message = gumroad_custom_field_content(sale, gumroad_custom_field_labels_message)
    if message == None: message = ''

    # Remove leading / trailing whitespace
    message = message.strip()
    
    # Normalize whitespace
    message = normalize_whitespace_for_user_generated(message)
    
    # Escape special characters
    message = escape_user_generated(message)
    
    # Debug
    if len(message) > 0:
        print("{} payed {} and left message: {}".format(name, sale['formatted_display_price'], message))
    
    # Remove message if it's contained in the name of the purchaser (Because we assume they did that accidentally)
    if len(message) > 0 and (message.lower() in name.replace(nbsp, ' ').lower()):
        print("{}'s message is contained in their name, so we're filtering it out".format(name))
        message = ''
        
    # Special requests & rules
    while True:
        
        name = name.replace(nbsp, ' ')

        if name == "🇹🇼 Eugene" and message == "Taiwan no.1":
            message = ''
            break
        
        # This is not a loop but a a makeshift goto statement
        break
    
    # Return
    return message

def gumroad_custom_field_content(sale, custom_field_labels):
    
    content = None
    if sale['has_custom_fields']:
        for label in custom_field_labels:
            content = sale['custom_fields'].get(label, None)
            if content != None:
                break

    return content

def normalize_whitespace_for_user_generated(text):
    # Replace all whitespace with a single space
    #   Prevents weird display in case users entered linebreaks or multiple spaces. (This has never happened at the time of writing, so this might be totally unnecessary)
    text = re.sub(r'\s+', ' ', text)
    return text

def escape_user_generated(text):
    
    # In some cases, users used characters that messed up up the markdown generation 
    #   (At the time of writing, there was only one instance of this, where someone used { and })
    
    # Remove { and } because it messes up python string formatting
    text = text.replace(r'{', r'(')
    text = text.replace(r'}', r')')
    
    # Escape special characters for markdown
    #   Edit: This is not really necessary. If someone wants to add markdown let them have their fun.
    # special_characters = ['\\', '`', '*', '_', '[', ']', '(', ')'] # Note: ChatGPT additionally recommened to escape: '+', '-', '.', '!', '|', '>', '#', '{', '}' - but I don't think that's necessary in our case.
    # for char in special_characters:
    #     if char in text:
    #         text = text.replace(char, f"\\{char}")

    return text

def round_to_multiple(n, multiple, rounding_fn=round):
    return rounding_fn(n / multiple) * multiple

#
# Retrieve/cache gumroad sales
#

def get_latest_sales(cache_file, cache_shelf_life, gumroad_api_key, gumroad_api_base, gumroad_sales_api, gumroad_product_ids, no_api):
    
    # Log
    
    print('Getting latest gumroad sales using cache file...')
    
    # Defining helper function for control flow 
    #   (Does python have goto?)
    
    cache = {}
    
    def get_stitched_sales(cache_file):
        
        # Try to get sales from the cache file, then load newer sales from the gumroad API, and then stitch the cached sales and the fresh sales together.
        
        nonlocal cache # This is sort of a 'secondary return value' from this function I guess?
        
        try:
            with open(cache_file, 'r') as file:
                cache = json.load(file)
        except FileNotFoundError:
            print("Sales cache file not found. Will load all sales from the Gumroad API...")
            return None

        # Return cached_sales instead of all_sales in case of no_api
        if no_api:
            print("Using cached_sales due to --no-api flag...")
            return cache['sales']
        
        # Check cache expiration
        if cache_shelf_life == "no_cache_expiration":
            print('no_cache_expiration is set. This is intended for testing purposes.')
        else: 
            cache_creation_date = datetime.datetime.strptime(cache['created_at'], gumroad_date_format) # We don't have to use the gumroad_date_format here, but why not
            cache_is_expired = datetime.datetime.utcnow() > (cache_creation_date + datetime.timedelta(hours=cache_shelf_life))
            if cache_is_expired:
                print('The cache is expired. Will load all sales from the Gumroad API...')
                return None

        # Extract sales from cache
        cached_sales = cache['sales']
        
        # Get date from which to fetch new sales
        latest_cached_sale = cached_sales[0] if len(cached_sales) > 0 else None
        latest_cached_sale_date = datetime.datetime.strptime(latest_cached_sale['created_at'], gumroad_date_format) 
        latest_cached_sale_day = babel.dates.format_datetime(datetime=latest_cached_sale_date, locale='en_US', format='yyyy-MM-dd') # YYYY-MM-DD format is required by gumroad sales fetching API according to docs. Not specifying `locale`` leads to weird issues in iTerm2 while still running fine from vscode Terminal. Weird.
        
        # Validate
        if not latest_cached_sale_day:
            print('Failed to get the day of the latest sale in the cache. Will load all sales from the Gumroad API...')
            return None
        
        # Get new sales
        new_sales = load_sales_from_api(gumroad_api_key, gumroad_api_base, gumroad_sales_api, gumroad_product_ids, after_day=latest_cached_sale_day)

        # Find index in cache to stitch together the new sales with the cache
        stitch_index = -1
        for i, sale in enumerate(new_sales):
            if sale['id'] == cached_sales[0]['id']: 
                stitch_index = i
                break
        
        # Validate
        #   That the cache and the newly fetched sales can be stitched together
        are_stitchable = stitch_index != -1
        if not are_stitchable:
            print('Failed to stitch new sales together with cached sales. Will load all sales from the Gumroad API...')
            return None

        # Get new_new_sales
        new_new_sales = new_sales[0:stitch_index]

        # Log
        print(f"Adding new sales to cache: {list(map(lambda x: display_name(x), new_new_sales))}...")
        
        # Stitch the sales together
        all_sales = new_new_sales + cached_sales
        
        # Return
        return all_sales
            
    # Try to get the stitched sales
    all_sales = get_stitched_sales(cache_file)
    
    # Fall back to loading ALL sales from the gumroad API
    cache_has_been_cleared = False
    if not all_sales and not no_api:
        print('Loading all sales fresh from the Gumroad API...')
        all_sales = load_sales_from_api(gumroad_api_key, gumroad_api_base, gumroad_sales_api, gumroad_product_ids, after_day=None)
        cache_has_been_cleared = True

    # Save the new sales to cache
    if not no_api:
        new_cache = {
            'created_at': datetime.datetime.utcnow().strftime(gumroad_date_format) if cache_has_been_cleared else cache['created_at'],
            'sales': all_sales,
        }
        with open(cache_file, 'w') as file:
            json.dump(new_cache, file)
    
    # Return
    return all_sales

def load_sales_from_api(gumroad_api_key, gumroad_api_base, gumroad_sales_api, gumroad_product_ids, after_day=None):
    
    # Load sales of the gumroad product on `after_day` and later
    
    sales = []
    
    for pid in gumroad_product_ids:
        
        page = 1
        api = gumroad_sales_api
        failed_attempts = 0

        while True:
            
            print('Fetching sales for product {} after date {} (page {})...'.format(pid, after_day, page))
            
            response = requests.get(
                gumroad_api_base + api, 
                headers={
                    'Content-Type': 'application/x-www-form-urlencoded'
                },
                params={
                    'access_token': gumroad_api_key,
                    'product_id': pid,
                    **({'after': after_day} if after_day else {})
                }
            )
            
            if response.status_code == 200:
                failed_attempts = 0
            else:
                failed_attempts += 1
                if response.status_code == 401:
                    print('(The request failed because it is unauthorized (status 401). This might be because you are not providing a correct Access Token. See --help for more info')
                    sys.exit(1)
                elif failed_attempts <= 10:
                    print(f'The HTTP request failed with status {response.status_code}. Since the the gumroad servers sometimes randomly fail (normally with code 5xx), were trying again...')
                    continue
                else:
                    print(f'The HTTP request failed with status {response.status_code}. Exiting script.')
                    sys.exit(1)
            
            response_dict = response.json()
            if response_dict['success'] != True:
                print('Gumroad API returned failure. Exiting script.')
                sys.exit(1)
            
            sales += response_dict['sales']
            
            if 'next_page_url' in response_dict:
                api = response_dict['next_page_url']
            else:
                break
            
            page += 1    
         
    # Sort sales by date
    #   I feel like the Gumroad api should already return stuff sorted by data but it doesn't seem to work at least as I'm using it at the time of writing
    sales.sort(key=(lambda sale: datetime.datetime.strptime(sale['created_at'], gumroad_date_format)), reverse=True)
    
    # Return 
    return sales

#
# Call main
#
if __name__ == "__main__":
    main()
