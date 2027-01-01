"""Fixed sentences for customers, for when the model is down, and for callers who may hear only one thing."""

OTHER_ACCOUNT = {"english": "the other account", "banglish": "oi account", "bangla": "ওই অ্যাকাউন্ট"}

# City Notice 2: whoever reports a theft from somebody else's account is told only that the report arrived.
RECEIVED = {
    "english": "Thank you. We have received your report and our fraud team has it. Please ask the owner of the account to "
               "contact their own bank at once, through the official hotline or a branch.",
    "banglish": "Dhonnobad. Apnar report amra peyechi, amader fraud team eta dekhche. Account er malik ke bolun ekhon-i nijer "
                "bank er official hotline e ba branch e jogajog korte.",
    "bangla": "ধন্যবাদ। আপনার অভিযোগ আমরা পেয়েছি এবং আমাদের ফ্রড টিম তা দেখছে। অ্যাকাউন্টের মালিককে এখনই তাঁর ব্যাংকের হটলাইন বা শাখায় "
              "যোগাযোগ করতে বলুন।"}

# A question that no notice, document or record answers.
NOT_KNOWN = {
    "english": "We have no information about this, so we would rather not guess. Please ask your branch or the official hotline.",
    "banglish": "Ei bishoye amader kache kono tottho nei, tai andaje kichu bolte chai na. Doya kore apnar branch e ba official "
                "hotline e jiggesh korun.",
    "bangla": "এ বিষয়ে আমাদের কাছে কোনো তথ্য নেই, তাই অনুমান করে কিছু বলতে চাই না। অনুগ্রহ করে আপনার শাখায় বা হটলাইনে জিজ্ঞাসা করুন।"}

NOT_YOURS = {
    "english": "We cannot share another person's balance or payments, not even with family. If the owner thinks that money is "
               "missing, please ask them to contact their bank themselves, right away.",
    "banglish": "Onno karo account er balance ba payment er tottho amra dite pari na, poribarer keu hoileo na. Account er malik er "
                "jodi mone hoy taka kom ache, take ekhon-i nijer bank e jogajog korte bolun.",
    "bangla": "অন্য কারও অ্যাকাউন্টের ব্যালেন্স বা লেনদেনের তথ্য আমরা দিতে পারি না, পরিবারের কেউ হলেও না। অ্যাকাউন্টের মালিকের যদি মনে হয় "
              "টাকা কমে গেছে, তাঁকে এখনই নিজের ব্যাংকে যোগাযোগ করতে বলুন।"}

MESSAGES = {
    "RECOVERED": {
        "english": "We found your {stolen} Tk and it is frozen for good. Your bank will contact you about getting it back.",
        "banglish": "Apnar {stolen} taka amra khuje peyechi ebong atke rekhechi, ekhon keu tulte parbe na. Ferot pawar jonno apnar "
                    "bank apnar sathe jogajog korbe.",
        "bangla": "আপনার {stolen} টাকা আমরা খুঁজে পেয়েছি এবং স্থায়ীভাবে আটকে রেখেছি। টাকা ফেরতের বিষয়ে আপনার ব্যাংক যোগাযোগ করবে।"},
    "PARTIAL": {
        "english": "We could save {saved} Tk of your {stolen} Tk. The rest was gone before it could be stopped. Please file a "
                   "police report.",
        "banglish": "Apnar {stolen} takar moddhe {saved} taka amra atkate perechi. Baki taka age-i chole giyechilo, seta bachate "
                    "pari ni. Doya kore thanay giye ekta GD korun.",
        "bangla": "আপনার {stolen} টাকার মধ্যে {saved} টাকা আমরা বাঁচাতে পেরেছি। বাকিটা আগেই চলে গেছে। অনুগ্রহ করে থানায় জিডি করুন।"},
    "LOST": {
        "english": "We are sorry. We followed your money but could not stop it in time. Please file a police report and contact "
                   "your bank.",
        "banglish": "Amra dukkhito. Apnar takar pichu niyechilam, kintu somoy moto atkate pari ni. Doya kore thanay giye ekta GD "
                    "korun ebong apnar bank e jogajog korun.",
        "bangla": "আমরা দুঃখিত। আপনার টাকার পথ অনুসরণ করেছি, কিন্তু সময়মতো আটকাতে পারিনি। অনুগ্রহ করে থানায় জিডি করুন ও ব্যাংকে যোগাযোগ করুন।"},
    "RELEASED": {
        "english": "The money in your account is free again. We are sorry for the trouble.",
        "banglish": "Apnar account er taka ekhon abar babohar korte parben. Osubidhar jonno amra dukkhito.",
        "bangla": "আপনার অ্যাকাউন্টের টাকা এখন আবার ব্যবহার করতে পারবেন। অসুবিধার জন্য আমরা দুঃখিত।"},
    "RELEASE_REFUSED": {
        "english": "We could not confirm where the money came from, so the freeze stays for now. Please bring proof to your branch.",
        "banglish": "Ei taka kothay theke eseche ta amra nishchit hote pari ni, tai ekhon taka atkano thakche. Proman niye apnar "
                    "branch e ashun.",
        "bangla": "টাকার উৎস আমরা নিশ্চিত করতে পারিনি, তাই আপাতত টাকা আটকে থাকছে। অনুগ্রহ করে প্রমাণসহ শাখায় যোগাযোগ করুন।"},
    "DUPLICATE": {
        "english": "This is already being handled in another case. You do not need to do anything.",
        "banglish": "Ei bishoyta amra arekta case e dekhchi. Apnar kichu korte hobe na.",
        "bangla": "বিষয়টি আরেকটি কেসে দেখা হচ্ছে। আপনাকে কিছু করতে হবে না।"},
    "REJECTED": {
        "english": "We checked your request and could not act on it. Please contact your bank's branch if you have more proof.",
        "banglish": "Apnar onurodh amra dekhechi, kintu babostha nite pari ni. Aro proman thakle apnar bank er branch e jogajog korun.",
        "bangla": "আপনার অনুরোধ আমরা যাচাই করেছি, কিন্তু ব্যবস্থা নিতে পারিনি। আরও প্রমাণ থাকলে ব্যাংকের শাখায় যোগাযোগ করুন।"},
}
